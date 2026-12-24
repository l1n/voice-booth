"""Publishing without the real sites: a stand-in Soundgasm on localhost (login with a CSRF token,
session cookie, multipart upload form, profile page) and the Reddit submit link.
Run: result/bin/python3 -I tests/publish_test.py"""
import argparse, contextlib, email.parser, email.policy, http.server, io, json, os, re, secrets, sys, tempfile, \
    threading, time, urllib.parse

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "src"))
LIB = tempfile.mkdtemp(prefix="booth-publish-")
os.environ["BOOTH_HOME"] = LIB

USER, PASSWORD = "testvoice", "correct horse"


class Fake(http.server.BaseHTTPRequestHandler):
    sessions, sounds, received = {}, [], []
    processing = []            # (ready at, slug, title): Soundgasm takes a while before a sound shows up
    delay = 0.4
    form_extra = ""            # extra fields in the upload form, per test
    reject = False             # re-show the form with an error instead of accepting
    silent = False             # re-show the bare form, as Soundgasm does for a title with emoji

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
        # the standing warning uses words a refusal would, so only what's new on the page may count
        return (f"<html><body><p>Uploads take a few minutes to process. DON'T upload anything you are not "
                f"authorized to! Uploads must be under 1GB.</p>{error}"
                "<form action='/upload' method='post' enctype='multipart/form-data'>"
                f"<input type='hidden' name='csrf_test_name' value='{s['csrf']}' />"
                "<input type='text' name='title' />"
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
            flash, s["flash"] = s.get("flash", ""), ""
            return self._send(200, self._upload_form(s, flash), sid)
        if path == f"/u/{USER}":
            for x in [x for x in Fake.processing if x[0] <= time.time()]:
                Fake.processing.remove(x)
                Fake.sounds.append(x[1:])
            links = "".join(f"<a href='/u/{USER}/{slug}'>{t}</a>"
                            + (f" <a href='/u/{USER}/{slug}/setPrivate'>private</a>" if s["user"] else "")
                            for slug, t in reversed(self.sounds))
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
            if len(got.get("title", "")) > 256:
                return self._send(200, self._upload_form(s, "<p>The Title field can not exceed 256 characters in length.</p>"
                                                            f"<p>{got.get('description', '')}</p>"), sid)
            if Fake.silent or any(ord(c) > 0xFFFF for c in got.get("title", "") + got.get("description", "")):
                return self._send(200, self._upload_form(s), sid)
            if Fake.reject or got.get("csrf_test_name") != s["csrf"] or not s["user"]:
                return self._send(200, self._upload_form(s, "<p class='error'>The filetype you are attempting to upload is not allowed.</p>"), sid)
            slug = re.sub(r"-+", "-", re.sub(r"[^A-Za-z0-9 -]", "", got["title"]).replace(" ", "-")).strip("-")
            Fake.processing.append((time.time() + Fake.delay, slug, got["title"]))
            s["flash"] = "<div class='alert'>Your file was successfully uploaded!</div>"
            return self._send(302, "", sid, "/upload")
        self._send(404, "nope", sid)


srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Fake)
threading.Thread(target=srv.serve_forever, daemon=True).start()
BASE = f"http://127.0.0.1:{srv.server_address[1]}"
os.environ["BOOTH_SOUNDGASM_URL"] = BASE

W_EMAIL, W_PASSWORD, W_CODE = "voice@example.com", "battery staple", "246810"


class FakeWhysper(http.server.BaseHTTPRequestHandler):
    """Whysper's API as its site uses it, and the storage it hands out addresses for."""
    sessions, stored, parts, tracks, posts, seen = {}, {}, {}, {}, [], []
    two_factor = False
    status_polls = 1           # "processing" this many times before "processed"

    def log_message(self, *a):
        pass

    def _cookies(self):
        return dict(re.findall(r"([\w-]+)=([^;]*)", self.headers.get("Cookie", "")))

    def _send(self, code, obj=None, cookies=()):
        self.send_response(code)
        for c in cookies:
            self.send_header("Set-Cookie", c + "; Path=/")
        data = json.dumps(obj).encode() if obj is not None else b""
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def _body(self):
        n = int(self.headers.get("Content-Length") or 0)
        return self.rfile.read(n) if n else b""

    def _session(self):
        return self.sessions.get(self._cookies().get("whysper_session"))

    def _guard(self):
        """What Sanctum checks: the site's Origin, and the XSRF header matching its cookie."""
        s = self._session()
        if self.headers.get("Origin") != WSITE:
            return self._send(403, {"message": "bad origin"}) or None
        if not s or urllib.parse.unquote(self._cookies().get("XSRF-TOKEN", "")) != self.headers.get("X-XSRF-TOKEN") \
                or self.headers.get("X-XSRF-TOKEN") != s["xsrf"]:
            return self._send(419, {"message": "CSRF token mismatch."}) or None
        return s

    def do_GET(self):
        u = urllib.parse.urlparse(self.path)
        q = dict(urllib.parse.parse_qsl(u.query))
        self.seen.append(("GET", u.path, self.headers.get("Cookie", "")))
        if u.path == "/api/sanctum/csrf-cookie":
            sid = self._cookies().get("whysper_session") if self._session() else secrets.token_hex(8)
            s = self.sessions.setdefault(sid, {"user": None})
            s["xsrf"] = secrets.token_hex(8) + "=/="
            return self._send(204, None, [f"XSRF-TOKEN={urllib.parse.quote(s['xsrf'])}", f"whysper_session={sid}"])
        s = self._session()
        if u.path == "/api/me":
            if not s or not s.get("user"):
                return self._send(401, {"message": "Unauthenticated."})
            return self._send(200, {"user": {"username": "testvoice", "settings": {"post_defaults_visibility": "members"}}})
        if not s or not s.get("user"):
            return self._send(401, {"message": "Unauthenticated."})
        if u.path == "/api/users/usrSomewriter/posts":
            # the writer's posts, two pages: a fill of someone else's, then the script itself
            if q.get("cursor") != "page2":
                return self._send(200, {"posts": [{"id": "OtherPost123", "title": "Garden Party", "tags": ["audio", "f4f"]}],
                                        "next_cursor": "page2"})
            return self._send(200, {"posts": [{"id": "ScRiPtPoSt12", "slug": "garden-party", "title": "Garden Party",
                                               "tags": ["script", "f4f"], "draft": False}], "next_cursor": None})
        if u.path == "/api/tracks/upload/url":
            key = "single-" + secrets.token_hex(4)
            return self._send(200, {"key": key, "url": f"{WAPI_HOST}/storage/{key}?sig=1"})
        if u.path == "/api/tracks/upload/status":
            k = q["key"]
            tr = self.tracks.get(k)
            if not tr:
                return self._send(404, {"message": "no such upload"})
            tr["polls"] += 1
            if tr["polls"] <= self.status_polls:
                return self._send(200, {"status": "processing", "phase": "encoding"})
            return self._send(200, {"status": "processed", "track": {"id": tr["id"], "title": tr["title"]}})
        self._send(404, {"message": "not found"})

    def do_PUT(self):
        u = urllib.parse.urlparse(self.path)
        self.seen.append(("PUT", u.path, self.headers.get("Cookie", "")))
        m = re.match(r"/storage/([\w-]+)(?:/part/(\d+))?$", u.path)
        if not m:
            return self._send(404, {"message": "not found"})
        data = self._body()
        if m.group(2):
            self.parts.setdefault(m.group(1), {})[int(m.group(2))] = data
        else:
            self.stored[m.group(1)] = data
        self._send(200, None)

    patches = []

    def do_PATCH(self):
        u = urllib.parse.urlparse(self.path)
        raw = self._body()
        s = self._guard()
        if not s:
            return
        if not s.get("user"):
            return self._send(401, {"message": "Unauthenticated."})
        self.patches.append((u.path, json.loads(raw or b"{}")))
        self._send(200, {"post": {"id": u.path.rsplit("/", 1)[-1], "draft": True}})

    def do_POST(self):
        u = urllib.parse.urlparse(self.path)
        self.seen.append(("POST", u.path, self.headers.get("Cookie", "")))
        raw = self._body()
        s = self._guard()
        if not s:
            return
        body = json.loads(raw or b"{}")
        if u.path == "/api/auth/login":
            if body.get("email") != W_EMAIL or body.get("password") != W_PASSWORD:
                return self._send(422, {"message": "These credentials do not match our records.",
                                        "errors": {"email": ["These credentials do not match our records."]}})
            if self.two_factor:
                s["pending"] = "tmp-" + secrets.token_hex(4)
                return self._send(200, {"temp_2fa_token": s["pending"]})
            s["user"] = W_EMAIL
            return self._send(204)
        if u.path == "/api/auth/2fa/verify":
            if body.get("temp_2fa_token") != s.get("pending") or body.get("code") != W_CODE:
                return self._send(400, {"code": "code_invalid"})
            s["user"] = W_EMAIL
            return self._send(204)
        if not s.get("user"):
            return self._send(401, {"message": "Unauthenticated."})
        if u.path == "/api/tracks/upload/multipart":
            key, ps = "multi-" + secrets.token_hex(4), 4096
            n = -(-int(body["size"]) // ps)
            return self._send(200, {"key": key, "upload_id": "up1", "part_size": ps,
                                    "part_urls": [f"{WAPI_HOST}/storage/{key}/part/{i + 1}?sig=1" for i in range(n)]})
        if u.path == "/api/tracks/upload/multipart/complete":
            ps = self.parts.get(body["key"], {})
            self.stored[body["key"]] = b"".join(ps[i] for i in sorted(ps))
            return self._send(200, {})
        if u.path == "/api/tracks/upload/process":
            if body["key"] not in self.stored:
                return self._send(422, {"message": "invalid_upload_key"})
            self.tracks[body["key"]] = {"id": "trk" + secrets.token_hex(4), "title": body["title"], "polls": 0}
            return self._send(202, {})
        if u.path == "/api/posts":
            self.posts.append(body)
            credits = [dict(c, user={"id": "usrSomewriter", "username": c["name"]}) if c["name"] == "somewriter" else c
                       for c in body.get("credits", [])]
            return self._send(201, {"post": {"id": "AbCdEfGhIjKl", "slug": "garden-party", "title": body["title"],
                                             "draft": bool(body.get("draft")), "credits": credits}})
        self._send(404, {"message": "not found"})


wsrv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), FakeWhysper)
threading.Thread(target=wsrv.serve_forever, daemon=True).start()
WAPI_HOST = f"http://127.0.0.1:{wsrv.server_address[1]}"
WSITE = "https://whysper.example"
os.environ["BOOTH_WHYSPER_API"] = WAPI_HOST + "/api"
os.environ["BOOTH_WHYSPER_URL"] = WSITE
from booth import cli, publish  # noqa: E402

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
checks["the writer's [Script Offer] becomes [Script Fill]"] = \
    publish.with_fill_tag("[F4F] Name [Script Offer] [Cozy]") == "[F4F] Name [Script Fill] [Cozy]"
checks["Soundgasm text leaves out emoji"] = \
    publish.soundgasm_text("[F4F] \U0001F346 Name \U0001F346 [Tag]") == "[F4F] Name [Tag]" \
    and publish.soundgasm_text("a \u2764\ufe0f b\n\nc") == "a \u2764\ufe0f b\n\nc" \
    and publish.soundgasm_text("x \U0001F469\U0001F3FD\u200d\U0001F4BB y \u2764\ufe0f\u200d\U0001F525 z") == "x y \u2764\ufe0f z"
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
before = set(s.sounds())
landed = s.upload(audio, r["title"], r["description"], upload_page=page, on_progress=fracs.append)
got = Fake.received[-1]
checks["upload sends title, description, CSRF token and the file intact"] = (
    got["title"] == r["title"] and got["description"] == r["description"]
    and got["csrf_test_name"] and got["audio_file"] == open(audio, "rb").read() and got["_filename"] == "x.mp3")
Fake.sounds.append(("F4M-Someone-Elses-Upload", "[F4M] Someone Else's Upload"))   # another upload, landing meanwhile
checks["an upload Soundgasm is still processing isn't found yet"] = s.find(r["title"], before, landed) is None
url = s.find(r["title"], before, landed, wait=5)
checks["the new sound's page is found once it's processed"] = url == f"{BASE}/u/{USER}/F4F-Rainy-Day-In-Cozy-Kissing-Rain-SFX"
checks["a sound is found by its title alone, not its /setPrivate link"] = s.find(r["title"]) == url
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
n = len(Fake.received)
try:
    s.upload(audio, "x" * 257, "d")
    checks["an over-long title is caught before sending"] = False
except publish.UploadError as e:
    checks["an over-long title is caught before sending"] = "256" in str(e) and len(Fake.received) == n
long = "[F4F] Name " + " ".join(f"[tag {i}]" for i in range(40))
checks["the Soundgasm title is fitted to 256 by dropping tags from the end"] = (
    len(publish.fit_title(long, 256)) <= 256 and long.startswith(publish.fit_title(long, 256))
    and publish.fit_title(long, 256).endswith("]"))
publish.SOUNDGASM_TITLE_MAX, keep_max = 10_000, publish.SOUNDGASM_TITLE_MAX
try:
    s.upload(audio, "y" * 257, "about the sound")
    checks["Soundgasm's own reason for a refusal is passed on"] = False
except publish.UploadError as e:
    checks["Soundgasm's own reason for a refusal is passed on"] = \
        "can not exceed 256" in str(e) and "about the sound" not in str(e)
publish.SOUNDGASM_TITLE_MAX = keep_max

publish.save_login(USER, PASSWORD)
checks["the login file is private (0600)"] = (os.stat(publish.LOGIN_FILE).st_mode & 0o777) == 0o600 \
    and publish.load_login() == {"username": USER, "password": PASSWORD}

# `booth publish` itself: a second project, uploaded once and never twice
proj2 = os.path.join(LIB, "projects", "demo2")
os.makedirs(os.path.join(proj2, "build"))
open(os.path.join(proj2, "source.html"), "w").write(
    "<html><head><title>somewriter: [F4F] Snow Day [Cozy] - scriptbin</title></head><body></body></html>")
json.dump({"source": "https://scriptbin.works/u/somewriter/snow-day"}, open(os.path.join(proj2, "project.json"), "w"))
publish.audio_for = lambda project, accept="", artist=None, log=print, fmt=None: audio
cli._clipboard = lambda text: True          # never touch the real clipboard from a test
pj = os.path.join(proj2, "publish.json")


def run(**kw):
    a = dict(name="demo2", soundgasm=False, find=False, again=False, yes=True, wait=5, reddit=False,
             login=False, check=False, json=False, no_open=True, offer=None, find_offer=False,
             whysper=False, whysper_url=None, whysper_login=False, whysper_check=False,
             whysper_draft=False, code=None, ao3=False, ao3_audio=None, ao3_url=None)
    a.update(kw)
    out = io.StringIO()
    try:
        with contextlib.redirect_stdout(out):
            cli.cmd_publish(argparse.Namespace(**a))
        return 0, out.getvalue()
    except SystemExit as e:
        return 1, str(e)


code, out = run(soundgasm=True)
saved = json.load(open(pj))
checks["booth publish uploads, waits for processing, and keeps the link"] = (
    code == 0 and saved.get("soundgasm_url", "").endswith("/F4F-Snow-Day-Cozy") and saved.get("uploaded"))
code, out = run(soundgasm=True)
checks["it won't upload a project twice"] = code == 1 and "already on Soundgasm" in out
json.dump({"uploaded": "2026-01-01 10:00:00"}, open(pj, "w"))
code, out = run(soundgasm=True)
checks["nor while Soundgasm is still processing the first upload"] = code == 1 and "still be processing" in out
os.remove(pj)
code, out = run(soundgasm=True)
checks["nor when the title is already on the profile"] = code == 1 and "already has a sound with this title" in out
code, out = run(find=True)
checks["--find picks up the link"] = code == 0 and json.load(open(pj)).get("soundgasm_url", "").endswith("/F4F-Snow-Day-Cozy")
Fake.delay = 30
code, out = run(soundgasm=True, again=True, wait=0.3)
checks["an upload still processing is noted, so it can't go twice"] = code == 0 and "still processing" in out \
    and json.load(open(pj)).get("uploaded") and not json.load(open(pj)).get("soundgasm_url")
Fake.delay, Fake.silent = 0.4, True
code, out = run(soundgasm=True, again=True, wait=0.5)
checks["an upload Soundgasm doesn't confirm, and that never shows up, is an error"] = \
    code == 1 and "without saying the upload went through" in out
Fake.silent = False
try:
    s.upload(audio, "[F4F] \U0001F346 Name", "d")
    checks["emoji are caught before sending"] = False
except publish.UploadError as e:
    checks["emoji are caught before sending"] = "\U0001F346" in str(e)
proj3 = os.path.join(LIB, "projects", "demo3")
os.makedirs(os.path.join(proj3, "build"))
open(os.path.join(proj3, "source.html"), "w").write(
    "<html><head><title>somewriter: [F4F] \U0001F346 Big Night \U0001F346 [Script Offer] [Cozy] - scriptbin</title></head></html>")
json.dump({"source": "https://scriptbin.works/s/abc"}, open(os.path.join(proj3, "project.json"), "w"))
d3 = publish.draft(proj3)
checks["the Soundgasm title drops emoji; the Reddit title keeps them"] = (
    d3["title"] == "[F4F] Big Night [Script Offer] [Cozy]"
    and d3["reddit_title"] == "[F4F] \U0001F346 Big Night \U0001F346 [Script Fill] [Cozy]")
# a subreddit's rules (publish.local.json): retired tags, stray words, content it no longer takes,
# banned words, and the script offer it wants linked
local = json.load(open(os.path.join(LIB, "publish.local.json")))
local["rules"] = {"subc": {"rename": {"Old Tag": "New Tag"}, "no_words_between_tags": True, "link_offer": True,
                           "not_allowed": ["forbidden"], "banned_words": ["badword"]}}
json.dump(local, open(os.path.join(LIB, "publish.local.json"), "w"))
proj4 = os.path.join(LIB, "projects", "demo4")
os.makedirs(os.path.join(proj4, "build"))
open(os.path.join(proj4, "source.html"), "w").write(
    "<html><head><title>somewriter: [F4F] (Long Version) Garden Party [Script Offer] [Old Tag] so [Cozy] [Picnic] - scriptbin</title></head></html>")
json.dump({"source": "https://scriptbin.works/s/garden"}, open(os.path.join(proj4, "project.json"), "w"))
json.dump({"subreddits": ["SubC"], "soundgasm_url": f"{BASE}/u/{USER}/garden"}, open(os.path.join(proj4, "publish.json"), "w"))
d4 = publish.draft(proj4)
checks["a subreddit's rules rename retired tags and drop words between tags"] = \
    d4["reddit_title"] == "[F4F] (Long Version) Garden Party [Script Fill] [New Tag] [Cozy] [Picnic]"
checks["the Soundgasm title keeps the script's tags as written"] = "[Old Tag] so [Cozy]" in d4["title"]
probs = publish.reddit_problems(d4)
checks["a missing script offer link is flagged"] = any("script offer" in x["message"] and not x["blocking"] for x in probs)
off = "https://www.reddit.com/r/SubC/comments/abc123/f4f_garden_party/"
d4["script_offer"] = off
publish.save(proj4, d4)
d4 = publish.draft(proj4)
body4 = publish.rendered(d4)["body"]
checks["the post links the script offer instead of the script"] = off in body4 and "scriptbin.works/s/garden" not in body4 \
    and not publish.reddit_problems(d4)
checks["Find on Reddit searches the writer's posts by the script's name"] = \
    urllib.parse.parse_qs(urllib.parse.urlparse(publish.offer_search_url(d4)).query)["q"] == ["author:somewriter Garden Party"]
d4["body"] = "{soundgasm}\n\nA badword here, and " + off
publish.save(proj4, d4)
checks["banned words are flagged"] = any("badword" in x["message"] for x in publish.reddit_problems(publish.draft(proj4)))
open(os.path.join(proj4, "source.html"), "w").write(
    "<html><head><title>somewriter: [F4F] Garden Party [Script Offer] [Forbidden] [Cozy] - scriptbin</title></head></html>")
d4["reddit_title"] = "[F4F] Garden Party [Script Fill] [Cozy]"      # the tag left off the post
publish.save(proj4, d4)
d4 = publish.draft(proj4)
checks["content a subreddit no longer takes blocks it, even with the tag left off"] = \
    any(x["blocking"] for x in publish.reddit_problems(d4)) and publish.reddit_submit_urls(d4) == []
local["rules"]["subd"] = {"split_gender_slash": True, "mandatory": ["Must Tag"], "min_content_tags": 3,
                          "needs": [{"if": "trigger", "tag": "Paired Tag"}],
                          "disclaimer": {"if": "grownup", "text": "Adults only."}}
json.dump(local, open(os.path.join(LIB, "publish.local.json"), "w"))
proj5 = os.path.join(LIB, "projects", "demo5")
os.makedirs(os.path.join(proj5, "build"))
open(os.path.join(proj5, "source.html"), "w").write(
    "<html><head><title>somewriter: [F4F/TF] Grownup Garden [Script Offer] [Cozy] [Must Tag] [Trigger Thing] - scriptbin</title></head></html>")
json.dump({"source": "https://scriptbin.works/s/g2"}, open(os.path.join(proj5, "project.json"), "w"))
json.dump({"subreddits": ["SubD"]}, open(os.path.join(proj5, "publish.json"), "w"))
d5 = publish.draft(proj5)
checks["slashed gender tags are split, mandatory tags moved just after [Script Fill]"] = \
    d5["reddit_title"] == "[F4F] [F4TF] Grownup Garden [Script Fill] [Must Tag] [Cozy] [Trigger Thing]"
msgs = [x["message"] for x in publish.reddit_problems(d5)]
checks["content that needs a tag is flagged without it"] = any("[Paired Tag]" in m for m in msgs)
checks["too few content tags are flagged"] = any("at least 3 content tags; this has 2" in m for m in msgs)
checks["a disclaimer the subreddit wants is added to the body"] = publish.rendered(d5)["body"].endswith("Adults only.")
# Whysper: the title without tags, the tags for its tag box, its own checks
wt, wtags = publish.whysper_title_tags("[F4F/TF] Garden Party [Script Offer] [Cozy] [Picnic] [cozy]", "somewriter")
checks["Whysper title drops the tags; tags get NSFW, Audio, Script Fill and the credit"] = (
    wt == "Garden Party" and wtags == ["F4F", "F4TF", "NSFW", "Audio", "Script Fill", "Cozy", "Picnic", "Script:@somewriter"])
wt, _ = publish.whysper_title_tags("[F4F] " + "word " * 40, "w")
checks["a long Whysper title is cut at a word to 100"] = len(wt) <= 100 and wt.endswith("…")
local["rules"]["whysper"] = {"needs": [{"if": "picnic", "tag": "Outdoors"}]}
json.dump(local, open(os.path.join(LIB, "publish.local.json"), "w"))
d4 = publish.draft(proj4)
wp = [x["message"] for x in publish.whysper_problems(d4)]
checks["Whysper's checks: a tag the content needs"] = any("[Outdoors]" in m for m in wp) \
    and not any("at least 3 tags" in m for m in wp)
few = [x["message"] for x in publish.whysper_problems(dict(d4, whysper_tags=["F4F", "NSFW", "Audio", "Cozy"]))]
checks["Whysper's checks: too few content tags, and a title over 100 blocks"] = \
    any("at least 3 tags" in m and "has 1" in m for m in few) and \
    any(x["blocking"] for x in publish.whysper_problems(dict(d4, whysper_title="x" * 101)))
checks["the Whysper post credits the writer and links the script offer"] = \
    "Script by u/somewriter: https://www.reddit.com/r/SubC/comments/" in publish.rendered(d4)["whysper_body"]
code, out = run(name="demo4", whysper=True)
checks["booth publish --whysper lays out the post"] = code == 0 and "Title:" in out and "Tags:" in out and "Script:@somewriter" in out
code, out = run(name="demo4", whysper_url="https://example.com/p/x")
checks["--whysper-url takes only a Whysper link"] = code == 1 and "isn't a Whysper link" in out
code, out = run(name="demo4", whysper_url="https://whysper.me/p/garden-party-abc")
checks["the Whysper post's link is kept"] = code == 0 and publish.draft(proj4)["whysper_url"] == "https://whysper.me/p/garden-party-abc"
code, out = run(name="demo4", offer="https://example.com/not-reddit")
checks["--offer takes only a Reddit post's link"] = code == 1 and "isn't a Reddit post" in out

logf = open(os.path.join(proj2, "build", "publish", "publish.log")).read()
checks["what happened is logged, without the password"] = "took the upload" in logf and PASSWORD not in logf


# a private upload ticks Soundgasm's private box; an ordinary one never does
Fake.form_extra, Fake.reject, Fake.silent = "<input type='checkbox' name='private' value='1' />", False, False
sg = publish.Soundgasm()
sg.login(USER, PASSWORD)
sg.upload(audio, "Private Proof", "")
plain = dict(Fake.received[-1])
sg.upload(audio, "Private Proof Two", "", private=True)
priv = dict(Fake.received[-1])
checks["a private upload ticks Soundgasm's private box, and only then"] = priv.get("private") == "1" and "private" not in plain
Fake.form_extra = ""
try:
    sg.upload(audio, "No Box", "", private=True)
    checks["a private upload refuses a form without the private box"] = False
except publish.UploadError as e:
    checks["a private upload refuses a form without the private box"] = "no private box" in str(e)

# Whysper's API: sign in (with two-factor), upload in one go or in parts, wait, save a draft
code, out = run(name=None, whysper_check=True)
checks["Whysper: no login saved is said plainly"] = code == 1 and "no Whysper login" in out
publish.save_whysper_login(W_EMAIL, "wrong")
code, out = run(name=None, whysper_check=True)
checks["Whysper: a wrong password is said plainly"] = code == 1 and "didn't accept that email" in out
publish.save_whysper_login(W_EMAIL, W_PASSWORD)
checks["Whysper: the saved login is readable only by you"] = os.stat(publish.WHYSPER_LOGIN_FILE).st_mode & 0o077 == 0
FakeWhysper.two_factor = True
code, out = run(name=None, whysper_check=True)
checks["Whysper: two-factor sign-in asks for the code"] = code == 1 and "two-factor code" in out
code, out = run(name=None, whysper_check=True, code=W_CODE)
checks["Whysper: signs in with the code, and knows the default visibility"] = code == 0 and "testvoice" in out and "members" in out
code, out = run(name=None, whysper_check=True)
checks["Whysper: the kept session needs no code the next time"] = code == 0 and "testvoice" in out
checks["Whysper: the kept session is readable only by you"] = os.stat(publish.WHYSPER_SESSION_FILE).st_mode & 0o077 == 0
# a draft, in parts (the stand-in's parts are 4 KB)
publish.WHYSPER_SINGLE_MAX = 1000
d4 = publish.draft(proj4)
d4["whysper_tags"] = ["F4F", "NSFW", "Audio", "Script Fill", "Cozy", "Picnic", "Old-Tag", "Script:@somewriter"]
d4.pop("whysper_url", None)          # the --whysper-url check above noted one
publish.save(proj4, d4)
FakeWhysper.posts.clear()
code, out = run(name="demo4", whysper_draft=True)
post = FakeWhysper.posts[-1] if FakeWhysper.posts else {}
stored = [v for k, v in FakeWhysper.stored.items() if k.startswith("multi-")]
checks["Whysper: the draft is uploaded in parts, whole"] = code == 0 and stored and stored[-1] == open(audio, "rb").read()
checks["Whysper: the post is a draft, with the track, tags apart from credits"] = (
    post.get("draft") is True and len(post.get("track_ids", [])) == 1
    and post.get("tags") == ["f4f", "nsfw", "audio", "script fill", "cozy", "picnic", "old tag"]
    and post.get("credits") == [{"role": "script", "name": "somewriter"}])
checks["Whysper: the post uses your default visibility and links the Soundgasm upload"] = (
    post.get("visibility") == "members" and post.get("links") == [{"url": f"{BASE}/u/{USER}/garden", "name": None}])
checks["Whysper: the draft's link is kept"] = publish.draft(proj4).get("whysper_url") == f"{WSITE}/p/garden-party-AbCdEfGhIjKl?edit=1"
checks["Whysper: the draft links the writer's script on Whysper, found on their second page"] = (
    ("/api/posts/AbCdEfGhIjKl", {"script_id": "ScRiPtPoSt12"}) in FakeWhysper.patches
    and publish.draft(proj4).get("whysper_script") == f"{WSITE}/p/garden-party-ScRiPtPoSt12")
checks["Whysper: your session never goes to storage"] = all(not c for m, p, c in FakeWhysper.seen if p.startswith("/storage/"))
code, out = run(name="demo4", whysper_draft=True)
checks["Whysper: won't make a second draft without --again"] = code == 1 and "already on Whysper" in out
# in one go, after the session ran out
publish.WHYSPER_SINGLE_MAX = 10 * 1024 * 1024
FakeWhysper.sessions.clear()
code, out = run(name="demo4", whysper_draft=True, again=True, code=W_CODE)
checks["Whysper: a small file goes in one go, signing in again when the session ran out"] = (
    code == 0 and any(k.startswith("single-") for k in FakeWhysper.stored) and len(FakeWhysper.posts) == 2)
FakeWhysper.posts.clear()
d4["whysper_tags"] = ["F4F", "NSFW", "Audio", "Request", "Cozy", "Picnic", "Old Tag"]
publish.save(proj4, d4)
code, out = run(name="demo4", whysper_draft=True, again=True)
checks["Whysper: a post with two flairs isn't sent"] = code == 1 and "exactly one" in out and not FakeWhysper.posts
d4["whysper_tags"] = ["F4F", "NSFW", "Audio", "Script Fill", "Cozy", "Picnic", "Old Tag"]
d4.pop("whysper_url", None)
publish.save(proj4, d4)
logw = open(os.path.join(proj4, "build", "publish", "publish.log")).read()
checks["Whysper: what happened is logged, without the password"] = "draft saved" in logw and W_PASSWORD not in logw
wsrv.shutdown()
srv.shutdown()
checks = {k: bool(v) for k, v in checks.items()}
for k, ok in checks.items():
    print(("  ok   " if ok else "  FAIL ") + k)
print(f"{sum(checks.values())}/{len(checks)} pass")
sys.exit(0 if all(checks.values()) else 1)
