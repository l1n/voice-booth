"""Publishing without the real sites: a stand-in Soundgasm on localhost (login with a CSRF token,
session cookie, multipart upload form, profile page) and the Reddit submit link.
Run: result/bin/python3 -I tests/publish_test.py"""
import email.parser, email.policy, http.server, json, os, re, secrets, sys, tempfile, threading, urllib.parse

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "src"))
LIB = tempfile.mkdtemp(prefix="booth-publish-")
os.environ["BOOTH_HOME"] = LIB
from booth import publish  # noqa: E402

USER, PASSWORD = "testvoice", "correct horse"


class Fake(http.server.BaseHTTPRequestHandler):
    sessions, sounds, received = {}, [], []
    form_extra = ""            # extra fields in the upload form, per test
    reject = False             # re-show the form with an error instead of accepting

    def log_message(self, *a):
        pass

    def _session(self):
        m = re.search(r"sid=(\w+)", self.headers.get("Cookie", ""))
        if m and m.group(1) in self.sessions:
            return m.group(1), self.sessions[m.group(1)]
        sid = secrets.token_hex(8)
        self.sessions[sid] = {"csrf": secrets.token_hex(8), "user": None}
        return sid, self.sessions[sid]

    def _send(self, code, body="", sid=None, location=None):
        self.send_response(code)
        if sid:
            self.send_header("Set-Cookie", f"sid={sid}; Path=/")
        if location:
            self.send_header("Location", location)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        data = body.encode()
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def _upload_form(self, s, error=""):
        return (f"<html><body>{error}<form action='/upload' method='post' enctype='multipart/form-data'>"
                f"<input type='hidden' name='csrf_test_name' value='{s['csrf']}' />"
                "<input type='text' name='title' maxlength='240' />"
                "<textarea name='description'></textarea>"
                f"{self.form_extra}"
                "<input type='file' name='audio_file' accept='.mp3,.m4a' />"
                "<input type='submit' name='submit' value='Upload' /></form></body></html>")

    def do_GET(self):
        sid, s = self._session()
        path = urllib.parse.urlparse(self.path).path
        if path == "/login":
            return self._send(200, f"<form action='https://ignored.example/login' method='post'>"
                                   f"<input type='hidden' name='csrf_test_name' value='{s['csrf']}' />"
                                   "<input type='text' name='username' /><input type='password' name='password' />"
                                   "<input type='submit' name='submit' value='Login' /></form>", sid)
        if path == "/upload":
            if not s["user"]:
                return self._send(302, "", sid, "/login")
            return self._send(200, self._upload_form(s), sid)
        if path == f"/u/{USER}":
            links = "".join(f"<a href='/u/{USER}/{slug}'>{t}</a>" for slug, t in reversed(self.sounds))
            return self._send(200, f"<html>{links}<a href='/u/{USER}'>profile</a></html>", sid)
        if path.startswith(f"/u/{USER}/"):
            return self._send(200, "<html>a sound</html>", sid)
        self._send(404, "nope", sid)

    def do_POST(self):
        sid, s = self._session()
        n = int(self.headers.get("Content-Length", 0))
        raw = self.rfile.read(n)
        path = urllib.parse.urlparse(self.path).path
        if path == "/login":
            f = dict(urllib.parse.parse_qsl(raw.decode()))
            if f.get("csrf_test_name") == s["csrf"] and f.get("username") == USER and f.get("password") == PASSWORD:
                s["user"] = USER
                return self._send(302, "", sid, f"/u/{USER}")
            return self._send(200, "<form><input type='password' name='password'></form>", sid)
        if path == "/upload":
            msg = email.parser.BytesParser(policy=email.policy.HTTP).parsebytes(
                b"Content-Type: " + self.headers["Content-Type"].encode() + b"\r\n\r\n" + raw)
            parts = {p.get_param("name", header="content-disposition"): p for p in msg.iter_parts()}
            got = {k: (p.get_payload(decode=True) if p.get_filename() else p.get_content()) for k, p in parts.items()}
            got["_filename"] = parts["audio_file"].get_filename() if "audio_file" in parts else None
            Fake.received.append(got)
            if Fake.reject or got.get("csrf_test_name") != s["csrf"] or not s["user"]:
                return self._send(200, self._upload_form(s, "<p class='error'>The filetype you are attempting to upload is not allowed.</p>"), sid)
            slug = re.sub(r"[^A-Za-z0-9]+", "-", got["title"]).strip("-")
            Fake.sounds.append((slug, got["title"]))
            return self._send(302, "", sid, f"/u/{USER}")
        self._send(404, "nope", sid)


srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Fake)
threading.Thread(target=srv.serve_forever, daemon=True).start()
BASE = f"http://127.0.0.1:{srv.server_address[1]}"

# a project as `booth new` leaves it
proj = os.path.join(LIB, "projects", "demo")
os.makedirs(os.path.join(proj, "build"))
open(os.path.join(proj, "source.html"), "w").write(
    "<html><head><title>somewriter: [F4F] Rainy Day In [Cozy] [Kissing] [Rain SFX] - scriptbin</title>"
    "<meta property=\"og:description\" content=\"short\" /></head><body><h4>Summary</h4>"
    "<p>It&#x27;s pouring outside, so you stay in.</p></body></html>")
json.dump({"source": "https://scriptbin.works/u/somewriter/rainy-day-in"}, open(os.path.join(proj, "project.json"), "w"))
json.dump({"subreddits": [{"match": r"\[F4F\]", "to": ["SubA"]}, {"match": ".", "to": ["SubB"]}]},
          open(os.path.join(LIB, "publish.local.json"), "w"))
audio = os.path.join(proj, "build", "x.mp3")
open(audio, "wb").write(os.urandom(300_000))

checks = {}
d = publish.draft(proj)
r = publish.rendered(d)
checks["title is the script's full title"] = d["title"] == "[F4F] Rainy Day In [Cozy] [Kissing] [Rain SFX]"
checks["reddit title puts [Script Fill] after the name"] = \
    d["reddit_title"] == "[F4F] Rainy Day In [Script Fill] [Cozy] [Kissing] [Rain SFX]"
checks["[Script Fill] isn't added twice"] = publish.with_fill_tag(d["reddit_title"]) == d["reddit_title"]
checks["a too-long reddit title drops tags from the end"] = \
    len(publish.with_fill_tag("[F4F] Name " + "[tag] " * 80)) <= 300
checks["subreddit from the local rules"] = d["subreddits"] == ["SubA"]
checks["description credits the writer, summary, script link"] = r["description"] == (
    "Script by u/somewriter\n\nIt's pouring outside, so you stay in.\n\nhttps://scriptbin.works/u/somewriter/rainy-day-in")
checks["no reddit link before the upload"] = publish.reddit_submit_urls(d) == []

# soundgasm: wrong password, then the real thing
s = publish.Soundgasm(BASE)
try:
    s.login(USER, "wrong")
    checks["a wrong password is refused"] = False
except publish.UploadError:
    checks["a wrong password is refused"] = True
# (the stand-in's login form names another host, as Soundgasm's names itself: the login still
# went only to the stand-in, or it couldn't have been refused above)
s = publish.Soundgasm(BASE)
page = s.login(USER, PASSWORD)
fracs = []
url = s.upload(audio, r["title"], r["description"], upload_page=page, on_progress=fracs.append)
got = Fake.received[-1]
checks["upload sends title, description, CSRF token and the file intact"] = (
    got["title"] == r["title"] and got["description"] == r["description"]
    and got["csrf_test_name"] and got["audio_file"] == open(audio, "rb").read() and got["_filename"] == "x.mp3")
checks["the new sound's page is found"] = url == f"{BASE}/u/{USER}/F4F-Rainy-Day-In-Cozy-Kissing-Rain-SFX"
checks["upload progress reaches 100%"] = bool(fracs) and abs(fracs[-1] - 1.0) < 1e-9 and fracs == sorted(fracs)

d.update(soundgasm_url=url)
publish.save(proj, d)
d2 = publish.draft(proj)
u = publish.reddit_submit_urls(d2)
q = dict(urllib.parse.parse_qsl(urllib.parse.urlparse(u[0]).query))
checks["reddit link: subreddit, title and Soundgasm link"] = (
    u[0].startswith("https://www.reddit.com/r/SubA/submit?") and q["url"] == url and q["title"] == d2["reddit_title"])
checks["body carries the Soundgasm link"] = publish.rendered(d2)["body"].startswith(url)
checks["edits and the upload stick in publish.json"] = d2["soundgasm_url"] == url and d2["subreddits"] == ["SubA"]

# what Booth won't do: guess at a required field, or call a refused upload a success
Fake.form_extra = "<input type='checkbox' name='agree_terms' required />"
try:
    s.upload(audio, "t", "d")
    checks["a required field Booth can't answer stops it"] = False
except publish.UploadError as e:
    checks["a required field Booth can't answer stops it"] = "agree_terms" in str(e)
Fake.form_extra, Fake.reject = "", True
try:
    s.upload(audio, "t", "d")
    checks["a refused upload is an error, with Soundgasm's reason"] = False
except publish.UploadError as e:
    checks["a refused upload is an error, with Soundgasm's reason"] = "filetype" in str(e)
Fake.reject = False
try:
    s.upload(audio, "x" * 241, "d")
    checks["an over-long title is caught before sending"] = False
except publish.UploadError as e:
    checks["an over-long title is caught before sending"] = "240" in str(e)

publish.save_login(USER, PASSWORD)
checks["the login file is private (0600)"] = (os.stat(publish.LOGIN_FILE).st_mode & 0o777) == 0o600 \
    and publish.load_login() == {"username": USER, "password": PASSWORD}

srv.shutdown()
for k, ok in checks.items():
    print(("  ok   " if ok else "  FAIL ") + k)
print(f"{sum(checks.values())}/{len(checks)} pass")
sys.exit(0 if all(checks.values()) else 1)
