"""Every `booth` run locks itself down before it does any work (see `confine`).

Booth decodes audio it downloads (Freesound clips, releases you make mic profiles from) with ffmpeg and libsndfile.
If such a file ever exploited a decoder bug, it should find nothing else of yours to read or
change. The lock is inherited by everything the run starts (ffmpeg, whisper):

  files    read and write: your Booth library, the speech models, the temp folder and the paths
           named on the command line. Read only: Booth's code and runtime and the system. The
           rest of your home folder: nothing.
  network  web requests (ports 80/443) only for commands that download something; `rec` also
           reaches its whisper-server on localhost. Everything else runs offline.

Linux: Landlock (kernel 5.19+; the network rules need 6.7+). macOS: the Seatbelt sandbox, unless
the run is already sandboxed (inside the standalone Booth.app, which has the App Sandbox).
Where neither is available Booth says so and runs unconfined. BOOTH_NO_SANDBOX=1 turns it off;
BOOTH_REQUIRE_SANDBOX=1 makes a missing sandbox an error.
"""
import ctypes, os, platform, sys
from dataclasses import dataclass, field


@dataclass
class Policy:
    rw: list = field(default_factory=list)       # folders (or files) to read and write
    ro: list = field(default_factory=list)       # to read (and run) only
    web: bool = False                            # outgoing connections to ports 80 and 443
    local_ports: list = field(default_factory=list)   # TCP ports to bind/connect on localhost


def _proxy_ports():
    ports = set()
    for k in ("https_proxy", "HTTPS_PROXY", "http_proxy", "HTTP_PROXY", "all_proxy", "ALL_PROXY"):
        v = os.environ.get(k, "")
        tail = v.rsplit(":", 1)[-1].strip("/") if v.count(":") >= 2 or ("://" not in v and ":" in v) else ""
        if tail.isdigit():
            ports.add(int(tail))
    return sorted(ports)


def _runtime_paths():
    """Where this interpreter, its packages and Booth's tools live (read and run only)."""
    from .paths import BIN
    out = {sys.prefix, sys.base_prefix, sys.exec_prefix, os.path.dirname(os.path.dirname(sys.executable)),
           os.path.dirname(os.path.dirname(os.path.abspath(__file__)))}
    out.update(p for p in sys.path if p and os.path.exists(p))
    if os.path.isdir(BIN):
        out.add(BIN)
        for f in os.listdir(BIN):
            out.add(os.path.dirname(os.path.dirname(os.path.realpath(os.path.join(BIN, f)))))
    for k in ("SSL_CERT_FILE", "SSL_CERT_DIR"):
        if os.environ.get(k):
            out.add(os.environ[k])
    return out


def _real(paths):
    seen = []
    for p in paths:
        if p:
            r = os.path.realpath(os.path.abspath(os.path.expanduser(p)))
            if r not in seen:
                seen.append(r)
    return seen


def status():
    """('landlock', abi) / ('seatbelt', None) / ('app-sandbox', None) / ('none', reason)."""
    if sys.platform == "darwin":
        if _darwin_sandboxed():
            return "app-sandbox", None
        return "seatbelt", None
    if sys.platform.startswith("linux"):
        abi = _landlock_abi()
        if abi >= 2:
            return "landlock", abi
        return "none", "Landlock isn't enabled in this kernel" if abi <= 0 else "this kernel's Landlock is too old (needs 5.19+)"
    return "none", f"no sandbox for {sys.platform}"


def confine(policy, log=None):
    """Apply `policy` to this process and everything it starts. Returns the mechanism used."""
    if os.environ.get("BOOTH_NO_SANDBOX") == "1":
        return "off"
    kind, info = status()
    if kind == "app-sandbox":
        return kind
    try:
        if kind == "seatbelt":
            _seatbelt(policy)
        elif kind == "landlock":
            _landlock(policy, info)
        else:
            raise OSError(info)
    except OSError as e:
        if os.environ.get("BOOTH_REQUIRE_SANDBOX") == "1":
            raise SystemExit(f"booth: couldn't sandbox this run ({e})")
        (log or (lambda m: print(m, file=sys.stderr)))(f"booth: running without a sandbox ({e})")
        return "none"
    return kind


# --- macOS: Seatbelt -------------------------------------------------------------------------

def _sb():
    return ctypes.CDLL("/usr/lib/libSystem.B.dylib", use_errno=True)


def _darwin_sandboxed():
    lib = _sb()
    lib.sandbox_check.restype = ctypes.c_int
    lib.sandbox_check.argtypes = [ctypes.c_int, ctypes.c_char_p, ctypes.c_int]
    return lib.sandbox_check(os.getpid(), None, 0) == 1


def _sbpl_str(p):
    return '"' + p.replace("\\", "\\\\").replace('"', '\\"') + '"'


def seatbelt_profile(policy):
    """The profile (SBPL; later rules win). Reads are shut off for your home folder and other
    volumes, writes everywhere, then opened up again for the paths in the policy."""
    import tempfile
    home = os.path.realpath(os.path.expanduser("~"))
    user_tmp = os.path.dirname(os.path.realpath(tempfile.gettempdir()))   # /private/var/folders/xx/yy
    rw = _real(policy.rw)
    ro = _real(list(policy.ro) + list(_runtime_paths()))
    sp = lambda ps: " ".join(f"(subpath {_sbpl_str(p)})" for p in ps)
    lines = [
        "(version 1)",
        "(allow default)",
        "(deny file-write*)",
        f"(allow file-write* (subpath \"/dev\") (subpath {_sbpl_str(user_tmp)}) {sp(rw)})",
        f"(deny file-read-data (subpath {_sbpl_str(home)}) (subpath \"/Volumes\"))",
        f"(allow file-read-data {sp(ro + rw)})",
        "(deny network-outbound (remote ip))",
        "(deny network-bind (local ip))",
        "(deny network-inbound (local ip))",
    ]
    if policy.web:
        ports = [80, 443] + _proxy_ports()
        lines.append("(allow network-outbound " + " ".join(f'(remote tcp "*:{p}")' for p in ports) + ")")
    for p in policy.local_ports:
        lines += [f'(allow network-bind (local ip "localhost:{p}"))',
                  f'(allow network-inbound (local ip "localhost:{p}"))',
                  f'(allow network-outbound (remote ip "localhost:{p}"))']
    return "\n".join(lines) + "\n"


def _seatbelt(policy):
    lib = _sb()
    lib.sandbox_init.restype = ctypes.c_int
    lib.sandbox_init.argtypes = [ctypes.c_char_p, ctypes.c_uint64, ctypes.POINTER(ctypes.c_char_p)]
    err = ctypes.c_char_p()
    if lib.sandbox_init(seatbelt_profile(policy).encode(), 0, ctypes.byref(err)) != 0:
        msg = err.value.decode(errors="replace") if err.value else "sandbox_init failed"
        raise OSError(msg)


# --- Linux: Landlock ---------------------------------------------------------------------------

_SYS = {"x86_64": (444, 445, 446), "aarch64": (444, 445, 446), "arm64": (444, 445, 446)}
EXECUTE, WRITE_FILE, READ_FILE, READ_DIR = 1 << 0, 1 << 1, 1 << 2, 1 << 3
REFER, TRUNCATE, IOCTL_DEV = 1 << 13, 1 << 14, 1 << 15
FILE_RIGHTS = EXECUTE | WRITE_FILE | READ_FILE | TRUNCATE | IOCTL_DEV
BIND_TCP, CONNECT_TCP = 1 << 0, 1 << 1
SCOPE_SIGNAL = 1 << 1
LINUX_RO = ["/nix/store", "/usr", "/lib", "/lib64", "/lib32", "/bin", "/sbin", "/etc", "/run", "/proc", "/sys", "/dev"]
LINUX_RW = ["/dev/null", "/dev/zero", "/dev/full", "/dev/random", "/dev/urandom", "/dev/tty", "/dev/pts",
            "/dev/shm", "/dev/snd"]


class _RulesetAttr(ctypes.Structure):
    _fields_ = [("fs", ctypes.c_uint64), ("net", ctypes.c_uint64), ("scoped", ctypes.c_uint64)]


class _PathBeneath(ctypes.Structure):
    _pack_ = 1
    _fields_ = [("allowed", ctypes.c_uint64), ("fd", ctypes.c_int32)]


class _NetPort(ctypes.Structure):
    _fields_ = [("allowed", ctypes.c_uint64), ("port", ctypes.c_uint64)]


def _libc():
    libc = ctypes.CDLL(None, use_errno=True)
    libc.syscall.restype = ctypes.c_long
    return libc


def _landlock_abi():
    nr = _SYS.get(platform.machine())
    if not nr:
        return 0
    r = _libc().syscall(ctypes.c_long(nr[0]), ctypes.c_void_p(None), ctypes.c_long(0), ctypes.c_long(1))
    return r if r > 0 else 0


def _landlock(policy, abi):
    libc = _libc()
    create, add, restrict = (ctypes.c_long(n) for n in _SYS[platform.machine()])
    fs = (1 << 13) - 1                       # ABI 1: execute .. make_sym
    if abi >= 2: fs |= REFER
    if abi >= 3: fs |= TRUNCATE
    if abi >= 5: fs |= IOCTL_DEV
    net = BIND_TCP | CONNECT_TCP if abi >= 4 else 0
    attr = _RulesetAttr(fs, net, SCOPE_SIGNAL if abi >= 6 else 0)
    size = 24 if abi >= 6 else 16 if abi >= 4 else 8
    fd = libc.syscall(create, ctypes.byref(attr), ctypes.c_size_t(size), ctypes.c_long(0))
    if fd < 0:
        raise OSError(ctypes.get_errno(), "landlock_create_ruleset: " + os.strerror(ctypes.get_errno()))

    def allow(path, rights):
        try:
            pfd = os.open(path, os.O_PATH | os.O_CLOEXEC)
        except OSError:
            return                            # not on this system
        try:
            if not os.path.isdir(path):
                rights &= FILE_RIGHTS
            pb = _PathBeneath(rights & fs, pfd)
            if libc.syscall(add, ctypes.c_long(fd), ctypes.c_long(1), ctypes.byref(pb), ctypes.c_long(0)) != 0:
                raise OSError(ctypes.get_errno(), f"landlock_add_rule {path}: " + os.strerror(ctypes.get_errno()))
        finally:
            os.close(pfd)

    def port(p, rights):
        np_ = _NetPort(rights, p)
        if libc.syscall(add, ctypes.c_long(fd), ctypes.c_long(2), ctypes.byref(np_), ctypes.c_long(0)) != 0:
            raise OSError(ctypes.get_errno(), f"landlock_add_rule port {p}: " + os.strerror(ctypes.get_errno()))

    import tempfile
    try:
        ro = EXECUTE | READ_FILE | READ_DIR
        for p in LINUX_RO + _real(list(policy.ro) + list(_runtime_paths())):
            allow(p, ro)
        for p in LINUX_RW + _real(list(policy.rw) + [tempfile.gettempdir()]):
            allow(p, fs)
        if net:
            if policy.web:
                for p in [80, 443, 53] + _proxy_ports():
                    port(p, CONNECT_TCP)
            for p in policy.local_ports:
                port(p, BIND_TCP | CONNECT_TCP)
        if libc.prctl(38, 1, 0, 0, 0) != 0:      # PR_SET_NO_NEW_PRIVS
            raise OSError(ctypes.get_errno(), "prctl(NO_NEW_PRIVS)")
        if libc.syscall(restrict, ctypes.c_long(fd), ctypes.c_long(0)) != 0:
            raise OSError(ctypes.get_errno(), "landlock_restrict_self: " + os.strerror(ctypes.get_errno()))
    finally:
        os.close(fd)
