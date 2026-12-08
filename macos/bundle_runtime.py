"""Make a Booth.app standalone: copy the parts of the Nix runtime that actually run into the
bundle (Python and the packages Booth imports, whisper.cpp, ffmpeg, and every library they load),
and rewrite their /nix/store references to paths inside it.

    result/bin/python3 -I macos/bundle_runtime.py REPO APP CA_BUNDLE

Only what Booth loads goes in: the packages its modules import, the standard library minus its tests, GUI and database modules, and the libraries all of
that links. Python files are precompiled (hash-checked, so a zip round trip can't make them
stale) because the signed bundle is read-only.

Layout made inside APP/Contents/Resources:
    app/booth             the command line (sets up paths, runs `python -m booth.cli`)
    app/src/booth/        Booth's Python sources
    app/tests/            the selftest's script
    runtime/python/       the interpreter and standard library
    runtime/site-packages the third-party packages Booth imports
    runtime/bin/          whisper-cli, whisper-server, ffmpeg, ffprobe, python3
    runtime/lib/          every other library they load (referenced via @loader_path)
    runtime/etc/          CA certificates for downloads
"""
import glob, os, py_compile, re, shutil, subprocess, sys, tempfile

REPO, APP, CACERT = map(os.path.abspath, sys.argv[1:4])
RES = os.path.join(APP, "Contents", "Resources")
RT = os.path.join(RES, "runtime")
CODE = os.path.join(RES, "app")
LIB = os.path.join(RT, "lib")
RESULT = os.path.join(REPO, "result")
STORE = "/nix/store/"
SKIP_DIRS = {"test", "tests", "idlelib", "tkinter", "turtledemo", "ensurepip", "__phello__", "pydoc_data"}
# standard-library packages and extension modules Booth never loads
SKIP_STDLIB = {"asyncio", "xmlrpc", "unittest", "_pyrepl", "venv", "sqlite3", "dbm", "wsgiref", "multiprocessing",
               "lib2to3", "pydoc.py", "doctest.py", "pdb.py", "turtle.py", "_pydecimal.py", "_pyio.py"}
SKIP_EXT = re.compile(r"^(_test|_ctypes_test|xxlimited|xxsubtype|_xxtestfuzz|_sqlite3|_curses_panel|_dbm|_gdbm|"
                      r"readline|_tkinter|_codecs_|_multibytecodec|_asyncio|_multiprocessing|_posixshmem|_lsprof|"
                      r"_xxinterp|_interp)")
SKIP_NUMPY = {"f2py", "testing", "typing", "_pyinstaller", "doc", "distutils"}   # build and test tooling


def out(*a):
    return subprocess.run(a, check=True, capture_output=True, text=True).stdout


def is_macho(p):
    if os.path.islink(p) or not os.path.isfile(p):
        return False
    with open(p, "rb") as f:
        return f.read(4) in (b"\xcf\xfa\xed\xfe", b"\xca\xfe\xba\xbe", b"\xfe\xed\xfa\xcf")


orig = {}          # bundle path -> the store file it came from
by_orig = {}       # store realpath -> bundle path


def copy_file(src, dst):
    real = os.path.realpath(src)
    os.makedirs(os.path.dirname(dst), exist_ok=True)
    shutil.copy2(real, dst)
    os.chmod(dst, os.stat(dst).st_mode | 0o200)
    orig[dst] = real
    by_orig.setdefault(real, dst)


def copy_tree(src, dst, skip=lambda rel: False):
    for dirpath, dirnames, filenames in os.walk(src, followlinks=True):
        rel = os.path.relpath(dirpath, src)
        dirnames[:] = [d for d in dirnames if d not in SKIP_DIRS and not skip(os.path.normpath(os.path.join(rel, d)))]
        for f in filenames:
            r = os.path.normpath(os.path.join(rel, f))
            if not skip(r):
                copy_file(os.path.join(dirpath, f), os.path.join(dst, r))


shutil.rmtree(RT, ignore_errors=True)
shutil.rmtree(CODE, ignore_errors=True)

# --- Python: interpreter + standard library ---------------------------------------------
py = os.path.join(RESULT, "bin", "python3")
prefix, ver, site_dir = out(py, "-I", "-c",
    # the interpreter itself, not the Nix env's wrapper (sys.base_prefix) that execs it
    "import sys,site,sysconfig; print(sysconfig.get_config_var('prefix')); print(f'{sys.version_info[0]}.{sys.version_info[1]}'); "
    "print(site.getsitepackages()[0])").split()
stdlib = os.path.join(prefix, "lib", f"python{ver}")
copy_file(os.path.join(prefix, "bin", f"python{ver}"), os.path.join(RT, "python", "bin", f"python{ver}"))
copy_tree(stdlib, os.path.join(RT, "python", "lib", f"python{ver}"),
          skip=lambda r: r == "site-packages" or r.startswith("config-") or r.split("/")[0] in SKIP_STDLIB
                         or (r.startswith("lib-dynload/") and SKIP_EXT.match(os.path.basename(r))))

# --- the third-party packages Booth imports (found by importing everything it uses) -------
probe = r'''
import importlib, os, pkgutil, sys
sys.path.insert(0, sys.argv[1])
import booth
for m in pkgutil.iter_modules(booth.__path__):
    importlib.import_module("booth." + m.name)
# modules Booth imports inside functions (found by scanning its sources)
src = " ".join(open(os.path.join(booth.__path__[0], f)).read() for f in os.listdir(booth.__path__[0]) if f.endswith(".py"))
lazy = set(re.findall(r"^\s*(?:from|import) ([a-z_][\w.]*)", src, re.M))
for m in sorted(lazy - {"booth"}) + ["soundfile", "sounddevice", "parselmouth", "rapidfuzz.fuzz", "rapidfuzz.process"]:
    if m.startswith("."):
        continue
    try:
        importlib.import_module(m)
    except OSError:          # sounddevice without an audio device still loads its library first
        pass
    except ImportError:
        pass                 # optional imports Booth guards itself
site = sys.argv[2]
tops = set()
for name, mod in list(sys.modules.items()):
    f = getattr(mod, "__file__", None) or ""
    if f.startswith(site + "/"):
        tops.add(os.path.relpath(f, site).split("/")[0])
print("\n".join(sorted(tops)))
'''
probe = "import re\n" + probe
tops = out(py, "-I", "-c", probe, os.path.join(REPO, "src"), site_dir).split()
SP = os.path.join(RT, "site-packages")
for t in tops:
    src = os.path.join(site_dir, t)
    if os.path.isdir(src):
        copy_tree(src, os.path.join(SP, t), skip=lambda r, t=t: t == "numpy" and r.split("/")[0] in SKIP_NUMPY)
    else:
        copy_file(src, os.path.join(SP, t))
for t in tops:      # the matching .dist-info (importlib.metadata lookups)
    stem = t.split(".")[0].lstrip("_").replace("-", "_").lower()
    for d in glob.glob(os.path.join(site_dir, "*.dist-info")):
        if os.path.basename(d).split("-")[0].replace("-", "_").lower() == stem:
            copy_tree(d, os.path.join(SP, os.path.basename(d)))
# the interpreter finds them through a .pth in its own site-packages (works even with -I)
pth_dir = os.path.join(RT, "python", "lib", f"python{ver}", "site-packages")
os.makedirs(pth_dir, exist_ok=True)
open(os.path.join(pth_dir, "booth-runtime.pth"), "w").write(os.path.relpath(SP, pth_dir) + "\n")

# --- tools ---------------------------------------------------------------------------------
for b in ("whisper-cli", "whisper-server", "ffmpeg", "ffprobe"):
    copy_file(os.path.join(RESULT, "bin", b), os.path.join(RT, "bin", b))

# --- Python sources that hard-code library paths (nixpkgs patches soundfile/sounddevice so) --
extra_libs, other_refs = [], []
lit = re.compile(r"""(['"])(/nix/store/[^'"\n]+?)\1""")
for p in glob.glob(os.path.join(RT, "**", "*.py"), recursive=True):
    s = open(p, encoding="utf-8", errors="surrogateescape").read()
    if STORE not in s:
        continue
    def fix(m):
        path = m.group(2)
        if re.search(r"\.(dylib|so)(\.\d+)*$", path) and os.path.exists(path):
            target = os.path.join(LIB, os.path.basename(path))
            extra_libs.append((path, target))
            rel = os.path.relpath(target, os.path.dirname(p))
            return f"__import__('os').path.join(__import__('os').path.dirname(__file__), {rel!r})"
        other_refs.append((os.path.relpath(p, RT), path))
        return m.group(0)
    s2 = lit.sub(fix, s)
    if s2 != s:
        open(p, "w", encoding="utf-8", errors="surrogateescape").write(s2)
        py_compile.compile(p, doraise=True)
for path, target in extra_libs:
    if not os.path.exists(target):
        copy_file(path, target)

# --- Mach-O: copy every library they load, and point them at the copies --------------------
def load_info(p):
    deps, rpaths, ident, cmd = [], [], None, None
    for line in out("otool", "-l", p).splitlines():
        line = line.strip()
        if line.startswith("cmd "):
            cmd = line.split()[1]
        elif line.startswith("name ") and cmd in ("LC_LOAD_DYLIB", "LC_LOAD_WEAK_DYLIB", "LC_REEXPORT_DYLIB", "LC_LOAD_UPWARD_DYLIB"):
            deps.append(line.split()[1])
        elif line.startswith("name ") and cmd == "LC_ID_DYLIB":
            ident = line.split()[1]
        elif line.startswith("path ") and cmd == "LC_RPATH":
            rpaths.append(line.split()[1])
    return deps, rpaths, ident


def resolve(dep, origin, rpaths):
    """The store file a load command refers to (None for system libraries)."""
    here = os.path.dirname(origin)
    if dep.startswith("@rpath/"):
        for r in rpaths:
            base = r.replace("@loader_path", here).replace("@executable_path", here)
            c = os.path.join(base, dep[len("@rpath/"):])
            if os.path.exists(c):
                return os.path.realpath(c), os.path.basename(dep)
        raise SystemExit(f"can't resolve {dep} for {origin} (rpaths {rpaths})")
    if dep.startswith("@loader_path/"):
        return os.path.realpath(os.path.join(here, dep[len("@loader_path/"):])), os.path.basename(dep)
    if dep.startswith(STORE):
        return os.path.realpath(dep), os.path.basename(dep)
    if dep.startswith(("/usr/lib/", "/System/")):
        return None
    raise SystemExit(f"unexpected library reference {dep} in {origin}")


def normalized(p, td, tag):
    c = os.path.join(td, tag)
    shutil.copyfile(p, c)
    subprocess.run(["codesign", "--remove-signature", c], capture_output=True)
    subprocess.run(["install_name_tool", "-id", "@rpath/x", c], capture_output=True)
    return open(c, "rb").read()


def same_as_copied(real):
    """A library we already bundled that's the same code under another name (nixpkgs' libblas
    is OpenBLAS with a different install name): use that copy instead of a second one."""
    size = os.path.getsize(real)
    for target, src in list(orig.items()):
        if target.startswith(LIB + "/") and abs(os.path.getsize(src) - size) < 4096:
            with tempfile.TemporaryDirectory() as td:
                if normalized(src, td, "a") == normalized(real, td, "b"):
                    by_orig[real] = target
                    return target
    return None


todo = [p for p in list(orig) if is_macho(p)]
done, changed = set(), 0
while todo:
    p = todo.pop()
    if p in done:
        continue
    done.add(p)
    deps, rpaths, ident = load_info(p)
    args = []
    for dep in deps:
        r = resolve(dep, orig[p], rpaths)
        if r is None:
            continue
        real, name = r
        target = by_orig.get(real)
        if target is None:
            target = same_as_copied(real)
        if target is None:
            target = os.path.join(LIB, name)
            if os.path.exists(target) and open(target, "rb").read() != open(real, "rb").read():
                # two different libraries with one name (e.g. Apple's and GNU libiconv): keep the
                # second under its package's name, as Nix does with store paths
                pkg = real[len(STORE):].split("/")[0].split("-", 1)[1]
                target = os.path.join(LIB, pkg, name)
            if os.path.exists(target):
                by_orig[real] = target
            else:
                copy_file(real, target)
            todo.append(target)
        args += ["-change", dep, "@loader_path/" + os.path.relpath(target, os.path.dirname(p))]
    if ident and ident.startswith(STORE):
        args += ["-id", "@rpath/" + os.path.basename(ident)]
    for r in rpaths:
        if r.startswith(STORE) or r.startswith("@loader_path") or r.startswith("@executable_path"):
            args += ["-delete_rpath", r]
    if args:
        subprocess.run(["install_name_tool", *args, p], check=True, capture_output=True)
        changed += 1
    subprocess.run(["/usr/bin/strip", "-x", p], check=True, capture_output=True)     # local symbols
    subprocess.run(["codesign", "--force", "--sign", "-", p], check=True, capture_output=True)

# --- certificates, launcher, Booth's sources --------------------------------------------------
os.makedirs(os.path.join(RT, "etc"), exist_ok=True)
shutil.copy(CACERT, os.path.join(RT, "etc", "ca-bundle.crt"))
open(os.path.join(RT, "bin", "python3"), "w").write(f'''#!/bin/sh
# Booth's bundled Python. Only system tools on PATH (a Nix or Homebrew one may be out of reach
# in the sandbox); its own CA certificates unless SSL_CERT_FILE names a file it can read.
export PATH=/usr/bin:/bin:/usr/sbin:/sbin
RT="$(cd "$(dirname "$0")/.." && pwd)"
# (NIX_SSL_CERT_FILE, from a Nix setup, would win over SSL_CERT_FILE in this OpenSSL: drop it)
unset NIX_SSL_CERT_FILE
head -c1 "${{SSL_CERT_FILE:-/nonexistent}}" >/dev/null 2>&1 || export SSL_CERT_FILE="$RT/etc/ca-bundle.crt"
export PYTHONNOUSERSITE=1 PYTHONDONTWRITEBYTECODE=1
# curses (`booth rec`): the terminal descriptions ncurses was built with live in /nix; use the system's
export TERMINFO_DIRS="${{TERMINFO_DIRS:+$TERMINFO_DIRS:}}/usr/share/terminfo"
unset PYTHONHOME
exec "$RT/python/bin/python{ver}" "$@"
''')
os.makedirs(CODE, exist_ok=True)
open(os.path.join(CODE, "booth"), "w").write('''#!/bin/sh
# Booth's command line, inside the standalone app. It works on the app's library and models, in
# the app's sandbox container (macOS may ask once whether your terminal may use them), unless
# BOOTH_HOME / BOOTH_MODELS say otherwise. Each run sandboxes itself (src/booth/sandbox.py).
export PATH=/usr/bin:/bin:/usr/sbin:/sbin
HERE="$(cd "$(dirname "$0")" && pwd)"
C="$HOME/Library/Containers/local.voicebooth.Booth/Data"
export BOOTH_BIN="$HERE/../runtime/bin"
export BOOTH_HOME="${BOOTH_HOME:-$C/Documents/Booth}"
export BOOTH_MODELS="${BOOTH_MODELS:-$C/Library/Application Support/Booth/models}"
export PYTHONPATH="$HERE/src"
exec "$HERE/../runtime/bin/python3" -m booth.cli "$@"
''')
for f in (os.path.join(RT, "bin", "python3"), os.path.join(CODE, "booth")):
    os.chmod(f, 0o755)
shutil.copytree(os.path.join(REPO, "src", "booth"), os.path.join(CODE, "src", "booth"),
                ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
os.makedirs(os.path.join(CODE, "tests"), exist_ok=True)
shutil.copy(os.path.join(REPO, "tests", "selftest_script.md"), os.path.join(CODE, "tests"))
shutil.copy(os.path.join(REPO, "LICENSE"), os.path.join(RES, "LICENSE"))

# precompile: the bundle is read-only once signed. Python and its packages ship as bytecode only
# (next to where each .py was; Python imports those without the source), Booth's own code keeps
# its sources, for readable tracebacks, with hash-checked .pyc files (timestamps don't survive
# every zip round trip). compileall runs in its own process: its workers re-import the main
# module, i.e. this script.
for d in glob.glob(os.path.join(RT, "**", "__pycache__"), recursive=True):
    shutil.rmtree(d)
def compile_(*args):
    r = subprocess.run([sys.executable, "-I", "-m", "compileall", "-q", "-j0", *args], capture_output=True, text=True)
    if r.returncode:
        print("note: some files didn't compile:", *r.stdout.splitlines()[:6], sep="\n  ")
compile_("-b", os.path.join(RT, "python", "lib"), SP)
for d, _, fs in os.walk(RT):
    for f in fs:
        if f.endswith(".py") and os.path.exists(os.path.join(d, f + "c")):
            os.remove(os.path.join(d, f))
compile_("--invalidation-mode", "unchecked-hash", os.path.join(CODE, "src"))

# --- report -------------------------------------------------------------------------------------
left = []
for dirpath, _, files in os.walk(RT):
    for f in files:
        p = os.path.join(dirpath, f)
        if is_macho(p):
            deps, rpaths, _ = load_info(p)
            left += [f"{os.path.relpath(p, RT)} -> {d}" for d in deps + rpaths if d.startswith(STORE)]
size = sum(os.path.getsize(os.path.join(d, f)) for d, _, fs in os.walk(RT) for f in fs)
print(f"python {ver}; packages: {', '.join(tops)}")
print(f"{len(done)} Mach-O files ({changed} rewritten); {sum(len(fs) for _, _, fs in os.walk(LIB))} libraries in runtime/lib; "
      f"{len(extra_libs)} library paths fixed in Python sources; runtime {size / 1e6:.0f} MB")
for o in sorted(set(other_refs))[:12]:
    print("  note: store path left in", o[0], "->", o[1][:90])
if left:
    print("STILL POINTING INTO /nix/store:", *left[:20], sep="\n  ")
    sys.exit(1)
