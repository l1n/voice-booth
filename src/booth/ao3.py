"""Podfics of works on the Archive of Our Own: importing the fic, and laying out the podfic's post.

A work comes from its link, or from an HTML file saved from AO3: its own Download ▸ HTML, or the
page saved from a browser. The files are the way in when AO3 turns programs away (it does when
it's busy) and for works only logged-in users can see. Booth asks AO3 for one page per import
and doesn't retry.

A fic is prose, so script.py reads it differently from a script: (parentheses) and [brackets] are
part of the text, and only a "[SFX: ...]" you add to script.md is a cue.

AO3 has no API and hosts no audio, so Booth doesn't post there. It lays out the fields of AO3's
New Work form the way podfics are usually posted: "[Podfic] Title", the fic's own rating, warnings,
fandoms and tags, then Podfic, Podfic Length and Audio Format tags, the fic as the work it's
inspired by, and a player in the text. You host the audio file, and post it yourself.
"""
import html, os, re, urllib.error, urllib.parse
from html.parser import HTMLParser

AO3 = os.environ.get("BOOTH_AO3_URL", "https://archiveofourown.org").rstrip("/")
NEW_WORK = "https://archiveofourown.org/works/new"
HOSTS = {"archiveofourown.org", "archiveofourown.com", "archiveofourown.net", "archiveofourown.gay",
         "ao3.org", "archive.transformativeworks.org"}
SAVE_HINT = ("Or open the work in your browser, use Download ▸ HTML at the top of it, "
             "and import that file instead.")


# the work's link -------------------------------------------------------------

def parse_url(url):
    """(work id, chapter id or None) for a link to a work on AO3, else None."""
    u = urllib.parse.urlparse(url)
    host = re.sub(r"^(www|secure|m|insecure)\.", "", (u.hostname or "").lower())
    m = re.search(r"/works/(\d+)(?:/chapters/(\d+))?", u.path)
    return m.groups() if host in HOSTS and m else None


def is_ao3(url):
    host = re.sub(r"^(www|secure|m|insecure)\.", "", (urllib.parse.urlparse(url).hostname or "").lower())
    return host in HOSTS


def fetch(url):
    """The work's page: all its chapters, or the one the link names."""
    from .fetch import _opener
    ids = parse_url(url)
    if not ids:
        raise SystemExit("that AO3 link isn't to a work (https://archiveofourown.org/works/...)")
    work, chapter = ids
    page = f"{AO3}/works/{work}" + (f"/chapters/{chapter}?" if chapter else "?view_full_work=true&") + "view_adult=true"
    try:
        r = _opener().open(page, timeout=60)
        body = r.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as e:
        if e.code == 404:
            raise SystemExit("AO3 has no work at that link (it may have been deleted)")
        if e.code in (403, 429) or e.code >= 500:
            raise SystemExit(f"AO3 is busy or turning programs away right now (HTTP {e.code}). "
                             f"Wait a while before trying again. {SAVE_HINT}")
        raise SystemExit(f"AO3 answered HTTP {e.code}")
    except (urllib.error.URLError, TimeoutError) as e:
        raise SystemExit(f"couldn't reach AO3: {getattr(e, 'reason', e)}")
    if "/users/login" in r.geturl():
        raise SystemExit(f"Only logged-in AO3 users can see that work. {SAVE_HINT}")
    return body


# reading the page -------------------------------------------------------------

VOID = {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "source", "track", "wbr"}
BLOCK = {"p", "div", "h1", "h2", "h3", "h4", "h5", "h6", "li", "ul", "ol", "dl", "dt", "dd", "blockquote", "pre",
         "table", "tr", "center", "details", "summary", "figure", "figcaption", "address"}
UNSPOKEN = {"script", "style", "img", "audio", "video", "iframe", "object", "embed"}


class Node:
    def __init__(self, tag, attrs=(), parent=None):
        self.tag, self.attrs, self.parent, self.kids = tag, dict(attrs), parent, []
        self.classes = (self.attrs.get("class") or "").split()

    def walk(self):
        """The elements under this one, in page order."""
        stack = [k for k in reversed(self.kids) if isinstance(k, Node)]
        while stack:
            n = stack.pop()
            yield n
            stack += [k for k in reversed(n.kids) if isinstance(k, Node)]

    def find(self, tag=None, cls=None, id=None):
        return next(self.all(tag, cls, id), None)

    def all(self, tag=None, cls=None, id=None):
        return (n for n in self.walk() if (tag is None or n.tag == tag) and (cls is None or cls in n.classes)
                and (id is None or n.attrs.get("id") == id))

    def inside(self, others):
        n = self.parent
        while n:
            if any(n is o for o in others):
                return True
            n = n.parent
        return False

    def text(self):
        return " ".join(markdown(self, marks=False).split())


class _Tree(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.root = self.cur = Node("")

    def handle_starttag(self, tag, attrs):
        n = Node(tag, attrs, self.cur)
        self.cur.kids.append(n)
        if tag not in VOID:
            self.cur = n

    def handle_startendtag(self, tag, attrs):
        self.cur.kids.append(Node(tag, attrs, self.cur))

    def handle_endtag(self, tag):
        n = self.cur
        while n and n.tag != tag:
            n = n.parent
        if n and n.parent:
            self.cur = n.parent

    def handle_data(self, data):
        self.cur.kids.append(data)


def markdown(node, marks=True):
    """An element as script.md text: a paragraph per block, *emphasis*, --- for a scene break."""
    out = []
    for k in node.kids:
        if isinstance(k, str):
            out.append(re.sub(r"\s+", " ", k))
        elif k.tag in UNSPOKEN or "landmark" in k.classes or "toc-heading" in k.classes:
            continue
        elif k.tag == "br":
            out.append("\n")
        elif k.tag == "hr":
            out.append("\n\n---\n\n")
        elif k.tag in BLOCK:
            out.append("\n\n" + markdown(k, marks) + "\n\n")
        else:
            t = markdown(k, marks)
            if marks and k.tag in ("em", "i", "strong", "b") and t.strip() and "\n\n" not in t and "*" not in t:
                core = t.strip()
                t = t[:len(t) - len(t.lstrip())] + f"*{core}*" + t[len(t.rstrip()):]
            out.append(t + (" " if k.tag in ("td", "th") else ""))
    return "".join(out)


def _tidy(s):
    s = re.sub(r"[ \t]*\n[ \t]*", "\n", s)
    return re.sub(r"\n{3,}", "\n\n", s).strip()


FIELDS = [("rating", "rating"), ("archive warning", "warnings"), ("categor", "categories"), ("fandom", "fandoms"),
          ("relationship", "relationships"), ("character", "characters"), ("additional tag", "tags")]


def parse_page(page):
    """(work, instructions, script) from an AO3 page or one of its HTML downloads, or None if it's
    neither. `work` is what the post needs to know; `instructions` is the summary and notes."""
    t = _Tree()
    t.feed(page)
    t.close()
    root = t.root
    saved = root.find(id="preface")                       # AO3's own HTML download
    top = root if saved else root.find(id="workskin")
    chapters = top and top.find(id="chapters")
    meta = root.find("dl", "tags") if saved else root.find("dl", "work")
    if not chapters or not meta:
        return None

    work = {"rating": None, "warnings": [], "categories": [], "fandoms": [], "relationships": [],
            "characters": [], "tags": [], "language": None}
    label, facts = "", ""
    for n in (k for k in meta.kids if isinstance(k, Node)):
        if n.tag == "dt":
            label = n.text().lower()
        elif n.tag == "dd":
            facts += f" {label} {n.text()}"
            for start, key in FIELDS:
                if label.startswith(start):
                    vals = [a.text() for a in n.all("a")]
                    work[key] = (vals or [None])[0] if key == "rating" else vals
            if label.startswith("language"):
                work["language"] = n.text()
    m = re.search(r"Chapters:\s*(\d+)/(\d+|\?)", facts)
    work["chapters"] = "/".join(m.groups()) if m else "1/1"

    head = (saved or top)
    title = saved.find("h1") if saved else top.find("h2", "title")
    by = head.find(cls="byline")
    work["title"] = title.text() if title else "Untitled"
    work["authors"] = ([a.text() for a in by.all("a") if a.attrs.get("rel") == "author"]
                       or [re.sub(r"^by\s+", "", by.text())]) if by else []
    m = re.search(r"originally on the.*?/works/(\d+)", page, re.S) if saved else \
        re.search(r"/downloads/(\d+)/|/works/(\d+)/(?:share|bookmarks|chapters|navigate)", page)
    wid = m and next(g for g in m.groups() if g)
    work["url"] = f"https://archiveofourown.org/works/{wid}" if wid else None

    # the story: the "userstuff" in the chapters that isn't a chapter's summary or notes
    if saved and "userstuff" in chapters.classes and not chapters.find("div", "userstuff"):
        texts = [chapters]                                 # a one-chapter download
    else:
        texts = [n for n in chapters.all("div", "userstuff")]
        texts = [n for n in texts if not n.inside(texts)]
    multi = work["chapters"] != "1/1"
    headings = [n for n in (chapters.all("h2", "heading") if saved else chapters.all("h3", "title"))
                if not n.inside(texts)] if multi else []
    work["chapter"] = None
    if multi and not saved and len(texts) == 1 and not work["chapters"].startswith("1/"):
        work["chapter"] = re.sub(r"\s+", " ", headings[0].text()).split(":")[0].strip() if headings else "one chapter"

    parts = [f"{work['title']}, by {writer(work)}."] if work["authors"] else [work["title"]]
    order = {id(n): i for i, n in enumerate(root.walk())}
    for n in sorted(headings + texts, key=lambda n: order[id(n)]):
        body = _tidy(markdown(n))
        if n in headings:
            body = "# " + re.sub(r"\s+", " ", n.text()).replace(" :", ":")
        if body:
            parts.append(body)

    # the summary and notes, each under its own label
    notes, chapter = [], None
    work["summary"] = ""
    for n in top.walk():
        if n in headings:
            chapter = n.text().split(":")[0].strip()
        if n.tag != "blockquote" or "userstuff" not in n.classes or n.inside(texts):
            continue
        sibs = [k for k in n.parent.kids if isinstance(k, Node)]
        before = [k for k in sibs[:sibs.index(n)] if k.tag in ("p", "h2", "h3", "h4")]
        lab = (before[-1].text().rstrip(":") if before else "") or "Notes"
        body = _tidy(markdown(n))
        if lab.lower() == "summary" and not n.inside([chapters]):
            work["summary"] = _tidy(markdown(n, marks=False))
        elif n.inside([chapters]) and chapter and "chapter" not in lab.lower():
            lab = f"{chapter} {lab}"
        notes.append(f"## {lab}\n\n{body}")
    script = "\n\n".join(parts) + "\n"
    return (work, "\n\n".join(notes) + "\n", script) if texts and len(parts) > 1 else None


def writer(work):
    return ", ".join(work["authors"][:-2] + [" & ".join(work["authors"][-2:])]) if work.get("authors") else ""


def full_title(work):
    return work["title"] + (f" ({work['chapter']})" if work.get("chapter") else "")


def release_title(work, limit=None):
    """'[Podfic] Title by author', for sites where the author isn't shown beside it."""
    t = f"[Podfic] {full_title(work)}" + (f" by {writer(work)}" if work.get("authors") else "")
    return t[:limit - 1].rstrip() + "…" if limit and len(t) > limit else t


# the post ---------------------------------------------------------------------

# AO3's canonical Podfic Length tags: (up to this many minutes, the tag's range)
LENGTHS = [(10, "0-10 Minutes"), (20, "10-20 Minutes"), (30, "20-30 Minutes"), (45, "30-45 Minutes"),
           (60, "45-60 Minutes"), (90, "1-1.5 Hours"), (120, "1.5-2 Hours"), (150, "2-2.5 Hours"),
           (180, "2.5-3 Hours"), (210, "3-3.5 Hours"), (240, "3.5-4 Hours"), (270, "4-4.5 Hours"),
           (300, "4.5-5 Hours"), (360, "5-6 Hours"), (420, "6-7 Hours"), (600, "7-10 Hours"),
           (900, "10-15 Hours"), (1200, "15-20 Hours")]
TITLE_MAX, SUMMARY_MAX, TAGS_MAX, TAG_MAX = 255, 1250, 75, 150
PERMISSION = re.compile(r"(?i)\s*(podfic|podficced|podfics|podficcers)\b.*\b(welcome|available|permission|allowed|friendly)\b.*")


def length_tag(seconds):
    return "Podfic Length: " + next((r for m, r in LENGTHS if seconds < m * 60), "Over 20 Hours")


def hms(seconds):
    s = int(round(seconds))
    return f"{s // 3600}:{s // 60 % 60:02d}:{s % 60:02d}"


def audio_format(url):
    """'MP3' for a link that's an audio file, None for one that looks like a web page."""
    m = re.search(r"\.(mp3|m4a|m4b|ogg|opus|flac|wav)$", urllib.parse.urlparse(url or "").path, re.I)
    return m and m.group(1).upper()


def default_tags(work, seconds, audio):
    """The fic's own tags, less the ones about podficcing it, then the ones about this podfic."""
    own = [t for t in work["tags"] if not PERMISSION.fullmatch(t)]
    pod = ["Podfic"] + ([length_tag(seconds)] if seconds else [])
    if audio:
        pod += [f"Audio Format: {audio_format(audio) or 'MP3'}", "Audio Format: Download", "Audio Format: Streaming"]
    have = {t.lower() for t in own}
    return own + [t for t in pod if t.lower() not in have]


def default_body(work, seconds, audio, elsewhere):
    """The work text: a player and a download link, the length, and the fic. AO3 adds the player's
    controls itself. `elsewhere` is [(site, link)] for the podfic's other homes."""
    e = html.escape
    out = []
    if audio or not elsewhere:
        a = e(audio) if audio else "{audio}"
        out += [f'<p><audio src="{a}"></audio></p>',
                f'<p><strong>Download:</strong> <a href="{a}">{audio_format(audio) or "MP3"}</a></p>']
    if elsewhere:
        out.append(f"<p><strong>{'Also on' if audio else 'Listen on'}:</strong> "
                   + ", ".join(f'<a href="{e(u)}">{e(n)}</a>' for n, u in elsewhere) + "</p>")
    if seconds:
        out.append(f"<p><strong>Length:</strong> {hms(seconds)}</p>")
    name = e(full_title(work))
    if work.get("url"):
        name = f'<a href="{e(work["url"])}">{name}</a>'
    out.append(f"<p><strong>Text:</strong> {name}" + (f" by {e(writer(work))}" if work.get("authors") else "") + "</p>")
    return "\n".join(out)


def post(d):
    """The New Work form's fields for this podfic (publish.py's draft `d`), with your edits, and
    what's wrong with them; None for a project that isn't of a fic from AO3."""
    work = d.get("ao3_work")
    if not work:
        return None
    seconds, audio = d.get("duration"), d.get("ao3_audio") or ""
    elsewhere = [("Soundgasm", d["soundgasm_url"])] if d.get("soundgasm_url") else []
    tags = d.get("ao3_tags") or default_tags(work, seconds, audio)
    body = d.get("ao3_body") or default_body(work, seconds, audio, elsewhere)
    if audio:
        body = body.replace("{audio}", html.escape(audio))
    p = {"title": d.get("ao3_title") or f"[Podfic] {full_title(work)}",
         "summary": d.get("ao3_summary") or work["summary"], "tags": tags, "body": body,
         "inspired_by": work["url"], "audio": audio, "url": d.get("ao3_url"),
         **{k: work[k] for k in ("rating", "warnings", "fandoms", "categories", "relationships", "characters", "language")}}
    out = []
    def say(msg, blocking=False):
        out.append({"sub": "ao3", "blocking": blocking, "message": msg})
    if "{audio}" in body:
        say("AO3 doesn't host audio: put the file on a host of your own and set its link", True)
    elif not re.search(r"<audio|<iframe|<embed", body):
        say("There's no player in the post, only links: set the audio file's direct link to add one")
    elif audio and html.escape(audio) not in body and audio not in body:
        say("The work text was edited and doesn't use the audio link you set")
    if audio and not audio_format(audio):
        say("The audio link doesn't look like it goes straight to a file (.mp3), so AO3's player may not play it")
    if not seconds:
        say("Build & Master first, so the post can give the podfic's length")
    if len(p["title"]) > TITLE_MAX:
        say(f"AO3 titles take at most {TITLE_MAX} characters; this is {len(p['title'])}", True)
    if len(p["summary"]) > SUMMARY_MAX:
        say(f"AO3 summaries take at most {SUMMARY_MAX} characters; this is {len(p['summary'])}", True)
    n = sum(len(p[k]) for k in ("fandoms", "relationships", "characters", "tags"))
    if n > TAGS_MAX:
        say(f"AO3 takes at most {TAGS_MAX} fandoms, relationships, characters and tags together; this has {n}", True)
    for t in tags:
        if len(t) > TAG_MAX:
            say(f"AO3 tags take at most {TAG_MAX} characters: “{t[:40]}…”", True)
    if not work["url"]:
        say("Booth couldn't tell the fic's link: add it yourself as the work this is inspired by")
    p["problems"] = out
    return p


def fields(p):
    """The form's fields in its order, as (label, text to paste)."""
    many = lambda k: ", ".join(p[k])
    return [("Rating", p["rating"] or ""), ("Archive Warnings", many("warnings")), ("Fandoms", many("fandoms")),
            ("Categories", many("categories")), ("Relationships", many("relationships")),
            ("Characters", many("characters")), ("Additional Tags", many("tags")), ("Work Title", p["title"]),
            ("Summary", p["summary"]), ("Inspired by (URL)", p["inspired_by"] or ""),
            ("Language", p["language"] or "")]
