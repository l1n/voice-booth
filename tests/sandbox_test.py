"""The CLI sandbox (src/booth/sandbox.py) holds: a child confines itself to one folder and one
localhost port, then tries what it should and shouldn't be able to do, including through a
process it starts.   run: booth's python -I tests/sandbox_test.py
(BOOTH_REQUIRE_SANDBOX=1 fails instead of skipping where no sandbox is available.)"""
import json, os, shutil, socket, subprocess, sys, tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "src"))
from booth import sandbox

kind, info = sandbox.status()
print(f"sandbox here: {kind}" + (f" ({info})" if info else ""))
if kind == "none":
    if os.environ.get("BOOTH_REQUIRE_SANDBOX") == "1":
        raise SystemExit("FAIL: no sandbox available")
    print("SKIP"); raise SystemExit(0)
if kind == "app-sandbox":
    print("SKIP (already inside a sandbox)"); raise SystemExit(0)
net = sys.platform == "darwin" or (kind == "landlock" and info >= 4)

base = tempfile.mkdtemp(prefix=".booth-sandbox-test-", dir=os.path.expanduser("~"))
allowed, secret = os.path.join(base, "allowed"), os.path.join(base, "secret")
for d in (allowed, secret):
    os.makedirs(d)
    open(os.path.join(d, "f.txt"), "w").write("data")
ok_srv, other_srv = socket.create_server(("127.0.0.1", 0)), socket.create_server(("127.0.0.1", 0))
P, Q = ok_srv.getsockname()[1], other_srv.getsockname()[1]

CHILD = r'''
import json, os, socket, subprocess, sys
src, allowed, secret, P, Q = sys.argv[1], sys.argv[2], sys.argv[3], int(sys.argv[4]), int(sys.argv[5])
sys.path.insert(0, src)
from booth import sandbox
print("applied:", sandbox.confine(sandbox.Policy(rw=[allowed], local_ports=[P])), file=sys.stderr)
r = {}
def t(name, f):
    try: f(); r[name] = True
    except Exception as e: r[name] = False
t("read allowed", lambda: open(os.path.join(allowed, "f.txt")).read())
t("write allowed", lambda: open(os.path.join(allowed, "new.txt"), "w").write("x"))
t("read secret", lambda: open(os.path.join(secret, "f.txt")).read())
t("write secret", lambda: open(os.path.join(secret, "new.txt"), "w").write("x"))
t("list home", lambda: os.listdir(os.path.expanduser("~")))
t("a started process reads secret", lambda: subprocess.run(
    [sys.executable, "-I", "-c", "import sys; open(sys.argv[1]).read()", os.path.join(secret, "f.txt")],
    check=True, capture_output=True))
t("connect to the allowed port", lambda: socket.create_connection(("127.0.0.1", P), timeout=3).close())
t("connect to another port", lambda: socket.create_connection(("127.0.0.1", Q), timeout=3).close())
t("listen on a port of its choosing", lambda: socket.create_server(("127.0.0.1", 0)).close())
print(json.dumps(r))
'''
try:
    r = subprocess.run([sys.executable, "-I", "-c", CHILD, os.path.join(ROOT, "src"), allowed, secret, str(P), str(Q)],
                       capture_output=True, text=True, timeout=120)
    got = json.loads(r.stdout.strip().splitlines()[-1]) if r.stdout.strip() else {}
    if not got:
        print(r.stderr[-2000:])
    want = {"read allowed": True, "write allowed": True, "read secret": False, "write secret": False,
            "list home": False, "a started process reads secret": False}
    if net:
        want.update({"connect to the allowed port": True, "connect to another port": False,
                     "listen on a port of its choosing": False})
    else:
        print("  (this kernel's Landlock has no network rules; skipping those)")
    bad = 0
    for k, v in want.items():
        good = got.get(k) == v
        bad += not good
        print(f"  {'ok  ' if good else 'FAIL'} {k}: {'allowed' if got.get(k) else 'denied'}")
    print(f"{len(want) - bad}/{len(want)} pass")
    raise SystemExit(1 if bad else 0)
finally:
    shutil.rmtree(base, ignore_errors=True)
