"""Podfics: importing works from AO3 (a stand-in on localhost, in AO3's own markup) and laying out
their posts. Run: result/bin/python3 -I tests/ao3_test.py"""
import argparse, contextlib, http.server, io, json, os, sys, tempfile, threading

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "src"))
LIB = tempfile.mkdtemp(prefix="booth-ao3-")
os.environ["BOOTH_HOME"] = LIB
os.environ["BOOTH_SFXROLES"] = "/nonexistent/sfxroles.json"


def dd(cls, label, *tags):
    links = "".join(f'<li><a class="tag" href="/tags/x/works">{t}</a></li>' for t in tags)
    return f'<dt class="{cls} tags">\n {label}:\n</dt><dd class="{cls} tags"><ul class="commas">{links}</ul></dd>'


META = (dd("rating", "Rating", "Teen And Up Audiences") + dd("warning", "Archive Warning", "No Archive Warnings Apply")
        + dd("category", "Category", "F/F") + dd("fandom", "Fandom", "Lighthouse &amp; Sons (Books)")
        + dd("relationship", "Relationship", "Ada/Bea") + dd("character", "Characters", "Ada", "Bea")
        + dd("freeform", "Additional Tags", "Fluff", "Rain", "Podfic Welcome"))
CH1 = ('<p>\n  <em>Rain</em>, again (of course).</p><p>“Stay—please…don’t go [not yet],” said <strong>Bea</strong>.<br />She meant it.</p>'
       '<hr /><p>&nbsp;</p><p align="center">* * *</p><div><p>Ada stayed.</p></div><img src="x.png" alt="art" />')
CH2 = '<p>Morning came.</p>'


def web(chapters, total, only=None):
    out = ""
    for n, (title, text) in enumerate(chapters, 1):
        if only and n != only:
            continue
        out += (f'<div class="chapter" id="chapter-{n}"><div class="chapter preface group"><h3 class="title">'
                f'<a href="/works/123/chapters/{n}0">Chapter {n}</a>: {title}\n</h3>'
                f'<div id="notes" class="notes module"><h3 class="heading">Notes:</h3><blockquote class="userstuff"><p>note {n}</p></blockquote></div></div>'
                f'<div class="userstuff module" role="article"><h3 class="landmark heading" id="work">Chapter Text</h3>{text}</div></div>')
    if total == "1/1":
        out = f'<h3 class="landmark heading" id="work">Work Text:</h3><div class="userstuff">{chapters[0][1]}</div>'
    return (f'<html><head><title>x</title></head><body><div id="main"><div class="work"><ul class="work navigation actions"><li>'
            f'<a href="/downloads/123/Rain.html?updated_at=1">HTML</a></li></ul><dl class="work meta group">{META}'
            f'<dt class="language">Language:</dt><dd class="language">English</dd><dt class="stats">Stats:</dt><dd class="stats"><dl class="stats">'
            f'<dt class="chapters">Chapters:</dt><dd class="chapters">{total}</dd></dl></dd></dl><div id="workskin">'
            f'<div class="preface group"><h2 class="title heading">\n Rain &amp; Light\n</h2><h3 class="byline heading">'
            f'<a rel="author" href="/users/a">keeper</a>, <a rel="author" href="/users/b">gull (tern)</a></h3>'
            f'<div class="summary module"><h3 class="heading">Summary:</h3><blockquote class="userstuff"><p>Two people &lt;3</p><p>and weather.</p></blockquote></div></div>'
            f'<div id="chapters" role="article">{out}</div></div></div>'
            f'<div id="feedback"><blockquote class="userstuff"><p>a comment</p></blockquote></div></div></body></html>')


def download(one):
    body = (f'<h2 class="toc-heading">Rain</h2>{CH1}' if one else "".join(
        f'<div class="meta group"><h2 class="heading">Chapter {n}: {t}</h2><p>Chapter Notes</p><blockquote class="userstuff"><p>note {n}</p></blockquote></div>'
        f'<div class="userstuff">{x}</div>' for n, (t, x) in enumerate((("Dusk", CH1), ("Dawn", CH2)), 1)))
    tags = "".join(f"<dt>{l}:</dt><dd>" + ", ".join(f'<a href="x">{t}</a>' for t in v) + "</dd>" for l, v in (
        ("Rating", ["Teen And Up Audiences"]), ("Archive Warning", ["No Archive Warnings Apply"]), ("Category", ["F/F"]),
        ("Fandom", ["Lighthouse &amp; Sons (Books)"]), ("Relationship", ["Ada/Bea"]), ("Characters", ["Ada", "Bea"]),
        ("Additional Tags", ["Fluff", "Rain", "Podfic Welcome"])))
    return (f'<html><body><div id="preface"><h2 class="toc-heading">Preface</h2><p class="message"><b>Rain</b><br />Posted originally on the '
            f'<a href="https://archiveofourown.org/">Archive of Our Own</a> at <a href="https://archiveofourown.org/works/123">https://archiveofourown.org/works/123</a>.</p>'
            f'<div class="meta"><dl class="tags">{tags}<dt>Language:</dt><dd>English</dd><dt>Stats:</dt><dd>Published: 2025-01-01\nChapters: {"1/1" if one else "2/2"}</dd></dl>'
            f'<h1>Rain &amp; Light</h1><div class="byline">by <a rel="author" href="x">keeper</a>, <a rel="author" href="x">gull (tern)</a></div>'
            f'<p>Summary</p><blockquote class="userstuff"><p>Two people &lt;3</p><p>and weather.</p></blockquote></div></div>'
            f'<div id="chapters" class="userstuff">{body}</div><div id="afterword"><p>End Notes</p><blockquote class="userstuff"><p>bye</p></blockquote></div></body></html>')


TWO = [("Dusk", CH1), ("Dawn", CH2)]


class FakeAO3(http.server.BaseHTTPRequestHandler):
    seen = []

    def log_message(self, *a):
        pass

    def do_GET(self):
        self.seen.append(self.path)
        path = self.path.split("?")[0]
        if path == "/works/429":
            self.send_response(429); self.end_headers(); return
        if path == "/works/77":
            self.send_response(302); self.send_header("Location", "/users/login?restricted=true"); self.end_headers(); return
        page = {"/works/123": web(TWO, "2/2"), "/works/123/chapters/20": web(TWO, "2/2", only=2),
                "/works/5": web(TWO[:1], "1/1"), "/users/login": "<html>log in</html>"}.get(path)
        self.send_response(200 if page else 404); self.end_headers()
        self.wfile.write((page or "").encode())


srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), FakeAO3)
threading.Thread(target=srv.serve_forever, daemon=True).start()
os.environ["BOOTH_AO3_URL"] = f"http://127.0.0.1:{srv.server_address[1]}"
from booth import ao3, cli, publish, render, script  # noqa: E402
from booth.fetch import import_script  # noqa: E402


def bring(src, name):
    p = os.path.join(LIB, "projects", name)
    try:
        import_script(src, p)
    except SystemExit as e:
        return p, str(e)
    return p, None


def saved(name, text):
    f = os.path.join(LIB, name)
    open(f, "w").write(text)
    return f


read = lambda p, f="script.md": open(os.path.join(p, f)).read()
checks = {}
p, err = bring("https://archiveofourown.org/works/123?view_adult=true#main", "rain")
s = read(p)
w = json.load(open(os.path.join(p, "project.json")))["work"]
checks["a work's link brings in all its chapters, in one request"] = err is None and FakeAO3.seen == \
    ["/works/123?view_full_work=true&view_adult=true"] and "# Chapter 1: Dusk" in s and "# Chapter 2: Dawn\n\nMorning came." in s
checks["it opens with the title and the authors"] = s.startswith("Rain & Light, by keeper & gull (tern).\n\n")
checks["notes, comments and hidden headings stay out of the script"] = not any(
    x in s for x in ("note 1", "comment", "Chapter Text", "Two people"))
checks["the summary and notes are kept beside it"] = "Two people <3" in read(p, "instructions.md") and "note 2" in read(p, "instructions.md")
checks["the fic's details are kept"] = (w["rating"], w["fandoms"], w["categories"], w["characters"], w["language"], w["chapter"]) == \
    ("Teen And Up Audiences", ["Lighthouse & Sons (Books)"], ["F/F"], ["Ada", "Bea"], "English", None) and w["url"].endswith("/works/123")
items, words = script.load(os.path.join(p, "script.md"))
say = [i for i in items if i["kind"] == "say"]
ws = [x["w"] for x in words]
checks["parentheses and brackets in a fic are read out"] = "of course" in " ".join(ws) and "not yet" in " ".join(ws)
checks["words joined by a dash or an ellipsis are separate words"] = all(x in ws for x in ("stay", "please", "don't"))
checks["scene breaks aren't lines"] = sum(i["kind"] == "sfx" for i in items) == 2 and all(i["w1"] > i["w0"] for i in say)
checks["a chapter's heading is read, without its #"] = any(i["raw"] == "Chapter 1: Dusk" for i in say)
cue = script.parse("One (two) [three].\n\n[SFX: door opens]\n\nFour [SFX: rain] five.", prose=True)
checks["an [SFX: ...] added to a fic is a cue"] = [c["kind"] for c in cue] == ["say", "sfx", "say"] and \
    cue[1]["cues"] == ["door opens"] and cue[2]["inline"][0]["cues"] == ["rain"] and cue[2]["inline"][0]["at_word"] == 1

p2, err = bring("https://www.ao3.org/works/123/chapters/20", "dawn")
checks["a chapter's link brings in that chapter"] = err is None and "Morning came." in read(p2) and "Ada stayed" not in read(p2) and \
    render.script_info(p2)["full_title"] == "Rain & Light (Chapter 2)"
p3, err = bring(saved("dl.html", download(False)), "dl")
checks["AO3's HTML download gives the same script and details"] = err is None and read(p3) == s and \
    json.load(open(os.path.join(p3, "project.json")))["work"] == w
p4, err = bring("https://archiveofourown.org/collections/fest/works/5", "one")
p5, err5 = bring(saved("one.html", download(True)), "one-dl")
checks["a one-chapter work comes in from either, with no heading"] = err is None and err5 is None and read(p4) == read(p5) and "#" not in read(p4)
_, e1 = bring("https://archiveofourown.org/works/429", "busy")
_, e2 = bring("https://archiveofourown.org/works/77", "locked")
_, e3 = bring("https://archiveofourown.org/works/404", "gone")
_, e4 = bring("https://archiveofourown.org/tags/Podfic", "tag")
_, e5 = bring(saved("other.html", "<html><body>hi</body></html>"), "other")
checks["busy, locked, missing and other pages say so"] = "HTTP 429" in e1 and "HTML" in e1 and "logged-in" in e2 and \
    "no work" in e3 and "isn't to a work" in e4 and "isn't a work saved" in e5
checks["a busy AO3 is asked once"] = sum(x.startswith("/works/429") for x in FakeAO3.seen) == 1
checks["an import that fails leaves no project"] = not os.path.exists(os.path.join(LIB, "projects", "busy"))

# the post
os.makedirs(os.path.join(p, "build", "publish"))
json.dump({"duration": 754.4}, open(os.path.join(p, "build", "render.json"), "w"))
d = publish.draft(p)
post = ao3.post(d)
checks["the AO3 title is [Podfic] and the fic's"] = post["title"] == "[Podfic] Rain & Light"
checks["the fic's tags carry over, less its podfic permission, plus the podfic's own"] = \
    post["tags"] == ["Fluff", "Rain", "Podfic", "Podfic Length: 10-20 Minutes"] and post["fandoms"] == w["fandoms"]
checks["it names the fic as its inspiration"] = post["inspired_by"] == "https://archiveofourown.org/works/123"
checks["with no audio link it isn't ready"] = any(x["blocking"] for x in post["problems"]) and "{audio}" in post["body"]
d["ao3_audio"] = "https://files.example/rain.mp3?a=1&b=2"
post = ao3.post(d)
checks["the player and download link the audio, escaped"] = not post["problems"] and \
    '<audio src="https://files.example/rain.mp3?a=1&amp;b=2"></audio>' in post["body"] and \
    "Rain &amp; Light</a> by keeper &amp; gull (tern)" in post["body"] and "0:12:34" in post["body"]
checks["its tags name the format"] = post["tags"][-3:] == ["Audio Format: MP3", "Audio Format: Download", "Audio Format: Streaming"]
checks["your own body gets the audio link too"] = ao3.post(dict(d, ao3_body="<audio src=\"{audio}\"></audio>"))["body"].count("files.example") == 1
checks["edited text that plays an older link is flagged"] = any("doesn't use" in x["message"] for x in ao3.post(
    dict(d, ao3_body='<audio src="https://files.example/old.mp3"></audio>'))["problems"])
checks["a page instead of a file is flagged"] = "straight to a file" in ao3.post(dict(d, ao3_audio="https://files.example/view"))["problems"][0]["message"]
sg = ao3.post(dict(d, ao3_audio=None, soundgasm_url="https://soundgasm.net/u/x/y"))
checks["with only a Soundgasm upload it links that, and says there's no player"] = "Listen on" in sg["body"] and \
    "<audio" not in sg["body"] and [x["blocking"] for x in sg["problems"]] == [False]
checks["too many tags are flagged"] = any(x["blocking"] for x in ao3.post(dict(d, ao3_tags=[str(i) for i in range(80)]))["problems"])
checks["length tags change at their edges"] = [ao3.length_tag(x) for x in (599, 600, 5400, 72000)] == \
    ["Podfic Length: " + x for x in ("0-10 Minutes", "10-20 Minutes", "1.5-2 Hours", "Over 20 Hours")]
r = publish.rendered(d)
checks["other sites get a podfic's title and credit, not a script fill's"] = \
    d["title"] == d["reddit_title"] == "[Podfic] Rain & Light by keeper & gull (tern)" and "Script" not in r["body"] + r["description"] \
    and "u/" not in r["body"].replace("/u/", "") and "https://archiveofourown.org/works/123" in r["description"]
checks["Whysper: the rating sets SFW, and nobody's account is credited"] = d["whysper_tags"][:3] == ["SFW", "Audio", "Podfic"] and \
    not any(t.startswith("Script") for t in d["whysper_tags"]) and "18+" not in r["whysper_body"]
json.dump({"subreddits": [{"match": ".", "to": ["Sub"]}], "rules": {"Sub": {"not_allowed": ["rain"]}}},
          open(os.path.join(LIB, "publish.local.json"), "w"))
checks["subreddits' rules go by the fic's tags"] = any(x["blocking"] for x in publish.reddit_problems(publish.draft(p)))
t = render.export_tags(p)
checks["exports are tagged as a podfic"] = t["genre"] == "Podfic" and t["comment"].startswith("Podfic of") and t["title"] == "Rain & Light"


def run(name="rain", **kw):
    a = dict(name=name, login=False, whysper_login=False, whysper_check=False, check=False, json=False, soundgasm=False, find=False,
             offer=None, whysper_url=None, ao3=False, ao3_audio=None, ao3_url=None, no_open=True)
    a.update(kw)
    out = io.StringIO()
    try:
        with contextlib.redirect_stdout(out):
            cli.cmd_publish(argparse.Namespace(**a))
        return 0, out.getvalue()
    except SystemExit as e:
        return 1, out.getvalue() + str(e)


publish.audio_for = lambda *a, **k: "/x/rain.mp3"
cli._clipboard = lambda text: True
code, out = run(ao3=True)
checks["booth publish --ao3 stops without an audio link"] = code == 1 and "must fix" in out and "/x/rain.mp3" in out
code, out = run(ao3_audio="https://files.example/rain.mp3", ao3=True)
checks["... and lays out the post with one, which it keeps"] = code == 0 and "[Podfic] Rain & Light" in out and \
    publish.draft(p)["ao3_audio"] == "https://files.example/rain.mp3"
checks["a link that could break out of the player is refused"] = run(ao3_audio='https://x/"><b>')[0] == 1 and run(ao3_audio="http://x/a.mp3")[0] == 1
run(ao3_url="https://archiveofourown.org/works/999")
checks["the post's link is kept"] = publish.draft(p)["ao3_url"].endswith("/999")
code, out = run(json=True)
checks["the app gets the post"] = json.loads(out)["ao3"]["url"].endswith("/999")
os.makedirs(os.path.join(LIB, "projects", "plain"))
json.dump({"source": "x.md"}, open(os.path.join(LIB, "projects", "plain", "project.json"), "w"))
checks["a script project has no AO3 post"] = run("plain", ao3=True)[0] == 1 and json.loads(run("plain", json=True)[1])["ao3"] is None
srv.shutdown()
for k, ok in checks.items():
    print(("  ok   " if ok else "  FAIL ") + k)
print(f"{sum(map(bool, checks.values()))}/{len(checks)} pass")
sys.exit(0 if all(checks.values()) else 1)
