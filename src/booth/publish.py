"""Publish a finished project: upload the master to Soundgasm, then post it to Reddit.

Soundgasm has no API. Booth logs in with your own account, which you save once (File ▸
Soundgasm Login… or `booth publish --login`). The login lives in the library as
`.soundgasm_login`, readable only by you. Booth then submits Soundgasm's own upload form.
Nothing is uploaded without an explicit go-ahead (the app asks; the command line needs --yes or a "y").

Reddit's API now needs Reddit's approval, so Booth doesn't post for you. It opens Reddit's submit
page with the title and the Soundgasm link filled in, and puts the post's body on the
clipboard. You choose flair, paste the body, and click Post.

Whysper has no public API either. Booth uses the one its own site does, with your login (File ▸
Whysper Login… or `booth publish --whysper-login`), kept as `.whysper_login` with its session in
`.whysper_session`, both readable only by you. It uploads the audio and saves the post as a
draft; you publish it on Whysper.

The draft (titles, description, body, subreddits) is saved in <project>/publish.json, so edits
stick. Templates can use {title} {writer} {script_url} {summary} {soundgasm}. Which subreddits a
post goes to comes from `publish.local.json` in the library:

    {"subreddits": [{"match": "\\\\[F4F\\\\]", "to": ["SomeSub"]}, {"match": ".", "to": ["OtherSub"]}]}

The first rule whose regex matches the title wins.

A podfic (a project of a fic from AO3) is titled and credited as one on every site, and gets an
AO3 post too; see ao3.py.
"""
import html, http.cookiejar, json, os, re, time, urllib.error, urllib.parse, urllib.request
from html.parser import HTMLParser

from . import ao3
from .paths import HOME

SOUNDGASM = os.environ.get("BOOTH_SOUNDGASM_URL", "https://soundgasm.net").rstrip("/")
UA = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) voice-booth"
FILL_TAG = "[Script Fill]"
REDDIT_TITLE_MAX = 300
SOUNDGASM_TITLE_MAX = 256        # Soundgasm's own limit; its form doesn't say so

DESCRIPTION = "Script by u/{writer}\n\n{summary}\n\n{script_url}"
BODY = "{soundgasm}\n\nScript by u/{writer}: {script_url}\n\n{summary}"

PODFIC_DESCRIPTION = "Podfic of \u201c{work}\u201d by {writer}\n\n{summary}\n\n{script_url}"
PODFIC_BODY = "{soundgasm}\n\nPodfic of \u201c{work}\u201d by {writer}: {script_url}\n\n{summary}"


# draft ----------------------------------------------------------------------

def script_summary(project):
    """The script's own summary (scriptbin's "Summary", else its og:description)."""
    p = os.path.join(project, "source.html")
    if not os.path.exists(p):
        return ""
    h = open(p, encoding="utf-8", errors="replace").read()
    m = re.search(r"<h4>\s*Summary\s*</h4>\s*<p>(.*?)</p>", h, re.S) or \
        re.search(r'<meta[^>]+property="og:description"[^>]+content="([^"]*)"', h)
    if not m:
        return ""
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", m.group(1)))).strip()


def with_fill_tag(title):
    """'[F4F] Name [tag] [tag]' -> '[F4F] Name [Script Fill] [tag] [tag]' (where fills put it).
    The writer's own [Script Offer] tag becomes [Script Fill] where it stands."""
    if FILL_TAG.lower() in title.lower():
        return title
    if re.search(r"\[\s*script\s+offer\s*\]", title, re.I):
        out = re.sub(r"\[\s*script\s+offer\s*\]", FILL_TAG, title, count=1, flags=re.I)
    else:
        m = re.match(r"^((?:\s*\[[^\]]*\])*)(.*?)(\s*\[.*)?$", title, re.S)
        lead, name, tags = m.group(1).strip(), m.group(2).strip(), (m.group(3) or "").strip()
        out = " ".join(x for x in (lead, name, FILL_TAG, tags) if x)
    return fit_title(out, REDDIT_TITLE_MAX)


def soundgasm_text(text):
    """Soundgasm silently drops an upload with emoji in its title or description (characters past
    U+FFFF, which its database can't store), so they're left out there; Reddit keeps them."""
    out = re.sub(r"[\U00010000-\U0010FFFF][\ufe0f\U0001F3FB-\U0001F3FF]*(?:\u200d\S\ufe0f?)*", "", text)
    out = re.sub(r"\u200d+(?=\s|$)|(?<=\s)\u200d+", "", out)          # a joiner left with nothing to join
    out = "".join(c for c in out if ord(c) <= 0xFFFF)
    return "\n".join(re.sub(r"[ \t]{2,}", " ", l).strip() for l in out.split("\n")).strip()


def fit_title(title, limit):
    """Too long for the site: drop whole tags from the end (the warnings up front stay)."""
    while len(title) > limit and re.search(r"\s*\[[^\]]*\]\s*$", title):
        title = re.sub(r"\s*\[[^\]]*\]\s*$", "", title)
    return title


def _local():
    p = os.path.join(HOME, "publish.local.json")
    if not os.path.exists(p):
        return {}
    try:
        return json.load(open(p))
    except ValueError as e:
        raise SystemExit(f"{p}: {e}")


def subreddits_for(title):
    for r in _local().get("subreddits", []):
        if re.search(r.get("match", "."), title, re.I):
            return list(r.get("to", []))
    return []


def sub_rules(subs):
    """publish.local.json's "rules" for these subreddits, as (name, rules). A subreddit's rules
    can hold:
      "rename" {old tag: new tag}      retired tags
      "split_gender_slash"            [F4F/TF] -> [F4F] [F4TF]
      "no_words_between_tags"
      "mandatory" [tag patterns]      moved to just after [Script Fill] (or the name)
      "needs" [{"if", "tag", "match"?, "note"?}]   content (tags matching "if") that needs a tag
      "min_content_tags" n
      "disclaimer" {"if", "text"}     added to the body when the titles match "if"
      "not_allowed" [tag patterns]    content the subreddit no longer takes at all
      "banned_words" [patterns]
      "link_offer"                    fills must link the writer's script offer on Reddit"""
    rules = {k.lower(): v for k, v in _local().get("rules", {}).items()}
    return [(s, rules[s.lower()]) for s in subs if s.lower() in rules]


FILL_RE = r"\[\s*(?:self[ -])?script\s+(?:fill|offer)\s*\]"


def _split_title(title):
    """'[X4X] Name [a] [b]' -> ('[X4X] Name ', '[a] [b]'): the gender tags and name, then the tags."""
    return re.match(r"^((?:\s*\[[^\]]*\])*[^\[]*)(.*)$", title, re.S).groups()


def _is(tag, pats):
    return any(re.fullmatch(r"\[\s*(?:" + p + r")\s*\]", tag, re.I) for p in pats)


def apply_rules(title, subs):
    """Fix what the subreddits' rules can: retired tags renamed, gender tags split, stray words
    between tags dropped, mandatory tags moved up front."""
    for _, r in sub_rules(subs):
        for old, new in r.get("rename", {}).items():
            title = re.sub(r"\[\s*" + re.escape(old) + r"\s*\]", f"[{new}]", title, flags=re.I)
        if r.get("split_gender_slash"):
            def split(m):
                first, rest = m.group(1), m.group(2).strip("/").split("/")
                speaker = first.split("4")[0]
                return " ".join(f"[{x}]" for x in [first] + [x if "4" in x else f"{speaker}4{x}" for x in rest])
            title = re.sub(r"\[\s*([A-Za-z]+4[A-Za-z]+)((?:/[A-Za-z0-9]+)+)\s*\]", split, title)
        if r.get("no_words_between_tags"):
            head, tags = _split_title(title)
            title = head + re.sub(r"\]\s+[^\[\]]*?[^\s\[\]][^\[\]]*?\s+\[", "] [", tags)
        if r.get("mandatory"):
            head, tags = _split_title(title)
            items = re.findall(r"\[[^\]]*\]", tags)
            if items and not re.sub(r"\[[^\]]*\]|\s", "", tags):        # only tags after the name
                fill = [t for t in items if re.fullmatch(FILL_RE, t, re.I)]
                mand = [t for t in items if t not in fill and _is(t, r["mandatory"])]
                rest = [t for t in items if t not in fill and t not in mand]
                title = head.rstrip() + " " + " ".join(fill + mand + rest)
    return title


def apply_body_rules(body, d):
    """Disclaimers the subreddits want in the body (e.g. "made by an adult, for adults")."""
    titles = " ".join((d.get("script_title") or "", d["title"], d["reddit_title"]))
    for _, r in sub_rules(d["subreddits"]):
        dis = r.get("disclaimer")
        if dis and re.search(dis["if"], titles, re.I) and dis["text"].lower() not in body.lower() \
                and not re.search(r"\b18\s*\+", body):
            body = body.rstrip() + "\n\n" + dis["text"]
    return body


def reddit_problems(d):
    """What the subreddits' rules say about this post, as {"sub", "blocking", "message"}. Content a
    subreddit no longer takes is judged by the script's own tags, so leaving a tag off the post
    doesn't hide it."""
    r = rendered(d)
    out = []
    for sub, rule in sub_rules(d["subreddits"]):
        tags = " ".join((d.get("script_title") or "", d["title"], r["reddit_title"]))
        for pat in rule.get("not_allowed", []):
            m = re.search(r"\[\s*(?:" + pat + r")\s*\]", tags, re.I)
            if m:
                out.append({"sub": sub, "blocking": True, "message":
                            f"r/{sub} no longer takes this content ({m.group(0)}); leaving the tag off doesn't change that"})
        for pat in rule.get("banned_words", []):
            m = re.search(r"\b(?:" + pat + r")\b", r["reddit_title"] + "\n" + r["body"], re.I)
            if m:
                out.append({"sub": sub, "blocking": False, "message": f"r/{sub} bans the word “{m.group(0)}”"})
        tag_text = " ".join(re.findall(r"\[([^\]]*)\]", tags))
        for n in rule.get("needs", []):
            want = n.get("match") or re.escape(n["tag"])
            if re.search(n["if"], tag_text, re.I) and not re.search(r"\[\s*(?:" + want + r")\s*\]", r["reddit_title"], re.I):
                out.append({"sub": sub, "blocking": False, "message":
                            f"r/{sub} wants the mandatory [{n['tag']}] tag here" + (f" ({n['note']})" if n.get("note") else "")})
        if rule.get("min_content_tags"):
            items = re.findall(r"\[[^\]]*\]", _split_title(r["reddit_title"])[1])
            n = sum(1 for t in items if not re.fullmatch(FILL_RE, t, re.I) and not _is(t, rule.get("mandatory", [])))
            if n < rule["min_content_tags"]:
                out.append({"sub": sub, "blocking": False, "message":
                            f"r/{sub} wants at least {rule['min_content_tags']} content tags; this has {n}"})
        if rule.get("link_offer") and not re.search(r"reddit\.com/r/\w+/comments/", r["body"]):
            out.append({"sub": sub, "blocking": False, "message":
                        f"r/{sub} wants fills to link the writer's script offer on Reddit: set Script offer on Reddit (Find on Reddit looks for it)"})
    return out


def _saved(project):
    p = os.path.join(project, "publish.json")
    return json.load(open(p)) if os.path.exists(p) else {}


def save(project, d):
    keep = {k: d[k] for k in ("title", "description", "reddit_title", "body", "subreddits",
                              "soundgasm_url", "uploaded", "file", "script_offer",
                              "whysper_title", "whysper_tags", "whysper_body", "whysper_url", "whysper_script",
                              "ao3_title", "ao3_summary", "ao3_tags", "ao3_body", "ao3_audio", "ao3_url")
            if d.get(k) not in (None, "", [])}
    json.dump(keep, open(os.path.join(project, "publish.json"), "w"), indent=1, ensure_ascii=False)


def draft(project):
    """Everything about the release: saved edits first, else what the script page says."""
    from .render import script_info, export_title
    si = script_info(project)
    s = _saved(project)
    work = si["work"]
    full = ao3.release_title(work) if work else si["full_title"] or export_title(project)
    base = s.get("title") or (ao3.release_title(work, SOUNDGASM_TITLE_MAX) if work else full)
    d = {"title": fit_title(soundgasm_text(base), SOUNDGASM_TITLE_MAX),
         "description": s.get("description") or (PODFIC_DESCRIPTION if work else DESCRIPTION),
         "body": s.get("body") or (PODFIC_BODY if work else BODY),
         "soundgasm_url": s.get("soundgasm_url"), "uploaded": s.get("uploaded"), "file": s.get("file"),
         "script_offer": s.get("script_offer")}
    d["subreddits"] = s.get("subreddits") or subreddits_for(d["title"])
    fresh = full if not s.get("title") else base
    d["reddit_title"] = apply_rules(s.get("reddit_title") or (fresh if work else with_fill_tag(fresh)), d["subreddits"])
    d["script_title"] = full
    if work:
        # the subreddits' rules go by the fic's own tags
        d["script_title"] = " ".join([ao3.full_title(work)] + [f"[{t}]" for t in work["warnings"] + work["tags"]])
    d["ao3_work"], d["duration"] = work, release_length(project)
    d.update({k: s.get(k) for k in ("ao3_title", "ao3_summary", "ao3_tags", "ao3_body", "ao3_audio", "ao3_url")})
    d["vars"] = {"title": d["title"], "writer": si["writer"] or "", "script_url": si["url"] or "",
                 "summary": work["summary"] if work else script_summary(project),
                 "work": si["full_title"] or "", "soundgasm": d["soundgasm_url"] or "{soundgasm}",
                 "script_link": d["script_offer"] or si["url"] or ""}
    wt, wtags = podfic_title_tags(work) if work else whysper_title_tags(full, si["writer"])
    d["whysper_title"] = s.get("whysper_title") or wt
    d["whysper_tags"] = s.get("whysper_tags") or rename_tags(wtags, "whysper")
    d["whysper_body"] = s.get("whysper_body") or (podfic_whysper_body(d["whysper_tags"]) if work else WHYSPER_BODY)
    d["whysper_url"] = s.get("whysper_url")
    d["whysper_script"] = s.get("whysper_script")
    return d


def release_length(project):
    """How long the mix is, in seconds, once there is one."""
    p = os.path.join(project, "build", "render.json")
    return json.load(open(p)).get("duration") if os.path.exists(p) else None


def fill(template, v):
    """Fill {name}s that we know; leave anything else (and stray braces) as written."""
    return re.sub(r"\{(\w+)\}", lambda m: str(v.get(m.group(1), m.group(0))), template).strip()


def credit_lines(text, writer):
    """Drop a 'Script by u/' line when the writer is unknown."""
    if writer:
        return text
    return "\n".join(l for l in text.split("\n") if "u/{writer}" not in l and not l.strip().endswith("u/"))


def rendered(d):
    v = d["vars"]
    body = fill(credit_lines(d["body"], v["writer"]), v)
    if d.get("script_offer") and v["script_url"] and d["script_offer"] not in body:
        body = body.replace(v["script_url"], d["script_offer"])     # Reddit wants the offer, not the script
    body = apply_body_rules(body, d)
    return {"title": d["title"],
            "description": soundgasm_text(fill(credit_lines(d["description"], v["writer"]), v)),
            "reddit_title": d["reddit_title"],
            "body": body,
            "whysper_body": fill(credit_lines(d.get("whysper_body") or WHYSPER_BODY, v["writer"]), v)}


# whysper --------------------------------------------------------------------
#
# Whysper (whysper.me) hosts the audio and the post together. It has no public API, so Booth
# prepares the post (a title without tags, the tags for its tag box, the body, an AAC file it
# plays as uploaded) and you post it there. Its tag rules beyond the basics below can go in
# publish.local.json under "rules" -> "whysper", like a subreddit's.

WHYSPER = "https://whysper.me"
WHYSPER_TITLE_MAX = 100
WHYSPER_BODY_MAX = 25_000
WHYSPER_BODY = ("{summary}\n\nScript by u/{writer}: {script_link}\n\n"
                "Voiced by an adult, for adults 18+. This is a work of fiction.")


def whysper_title_tags(full, writer):
    """'[F4F] Name [Script Offer] [a] [b]' -> ('Name', ['F4F', 'NSFW', 'Audio', 'Script Fill', 'a', 'b',
    'Script:@writer']): Whysper wants the title without tags and the tags in their own box."""
    head, rest = _split_title(full)
    name = " ".join(re.sub(r"\[[^\]]*\]", " ", head).split())
    if len(name) > WHYSPER_TITLE_MAX:
        name = name[:WHYSPER_TITLE_MAX - 1].rsplit(" ", 1)[0].rstrip(" ,;:-") + "…"
    lead, tags = [], []
    for t in re.findall(r"\[([^\]]*)\]", head) + ["\0"] + re.findall(r"\[([^\]]*)\]", rest):
        if t == "\0":
            lead, tags = tags, []
            continue
        t = " ".join(t.split())
        m = re.fullmatch(r"([A-Za-z]+4[A-Za-z]+)((?:/[A-Za-z0-9]+)+)", t)
        if m:
            sp = m.group(1).split("4")[0]
            tags += [m.group(1)] + [x if "4" in x else f"{sp}4{x}" for x in m.group(2).strip("/").split("/")]
            continue
        if re.fullmatch(r"(?i)script\s+offer", t):
            t = FILL_TAG.strip("[]")
        if t:
            tags.append(t)
    out = lead + ([] if any(x.lower() in ("nsfw", "sfw") for x in lead + tags) else ["NSFW"]) + ["Audio"]
    if writer and not any(x.lower() == FILL_TAG.strip("[]").lower() for x in tags):
        out.append(FILL_TAG.strip("[]"))
    out += tags + ([f"Script:@{writer}"] if writer else [])
    seen, uniq = set(), []
    for t in out:
        if t.lower() not in seen:
            seen.add(t.lower())
            uniq.append(t)
    return name, uniq[:100]


def podfic_title_tags(work):
    """A podfic's Whysper title and tags. The author is credited in the body: a Script:@ credit
    names a Whysper account, and an AO3 name may be someone else's there."""
    name = f"{ao3.full_title(work)} by {ao3.writer(work)} (podfic)" if work["authors"] else f"{ao3.full_title(work)} (podfic)"
    if len(name) > WHYSPER_TITLE_MAX:
        name = name[:WHYSPER_TITLE_MAX - 1].rstrip(" ,;:-") + "\u2026"
    sfw = work["rating"] in ("General Audiences", "Teen And Up Audiences")
    tags = ["SFW" if sfw else "NSFW", "Audio", "Podfic"] + work["fandoms"] + work["relationships"] \
        + [t for t in work["warnings"] if not re.match(r"(?i)no archive|(creator )?chose not|choose not", t)] \
        + [t for t in work["tags"] if not ao3.PERMISSION.fullmatch(t)]
    return name, list({t.lower(): t for t in reversed(tags)}.values())[::-1][:100]


def podfic_whysper_body(tags):
    return "{summary}\n\nPodfic of \u201c{work}\u201d by {writer}: {script_link}" + (
        "\n\nVoiced by an adult, for adults 18+. This is a work of fiction." if "NSFW" in tags else "")


def rename_tags(tags, dest):
    for _, r in sub_rules([dest]):
        ren = {k.lower(): v for k, v in r.get("rename", {}).items()}
        tags = [ren.get(t.lower(), t) for t in tags]
    return tags


def whysper_problems(d):
    """What's wrong with the Whysper post, by Whysper's own limits and any "whysper" rules."""
    r = rendered(d)
    tags, out = d["whysper_tags"], []
    def say(msg, blocking=False):
        out.append({"sub": "whysper", "blocking": blocking, "message": msg})
    if not d["whysper_title"].strip():
        say("Whysper needs a title", True)
    elif len(d["whysper_title"]) > WHYSPER_TITLE_MAX:
        say(f"Whysper titles take at most {WHYSPER_TITLE_MAX} characters; this is {len(d['whysper_title'])}", True)
    if not r["whysper_body"].strip():
        say("Whysper needs some text in the post", True)
    elif len(r["whysper_body"]) > WHYSPER_BODY_MAX:
        say(f"Whysper posts take at most {WHYSPER_BODY_MAX} characters; this is {len(r['whysper_body'])}", True)
    if len(tags) > 100:
        say(f"Whysper takes at most 100 tags; this has {len(tags)}", True)
    if not any(t.lower() in ("nsfw", "sfw") for t in tags):
        say("Whysper wants an NSFW or SFW tag")
    flairs = sorted({whysper_tag(t) for t in tags} & set(WHYSPER_FLAIRS))
    if len(flairs) != 1:
        say("Whysper wants exactly one of the tags Audio, Script, Mega Collab, Request, General"
            + (f"; this has {', '.join(flairs)}" if flairs else ""), True)
    if any(re.search(r"://|www\.", t) for t in tags):
        say("Whysper's tags can't hold links", True)
    if not any(re.fullmatch(r"[A-Za-z]+4[A-Za-z]+", t) for t in tags):
        say("Whysper wants a gender tag (Speaker4Listener, e.g. F4A)")
    plain = [t for t in tags if not re.fullmatch(r"(?i)[A-Za-z]+4[A-Za-z]+|n?sfw|audio|script fill|\w+:@\S+", t)]
    if len(plain) < 3:
        say(f"Whysper wants at least 3 tags about the content; this has {len(plain)}")
    text = " ".join(tags)
    for _, rule in sub_rules(["whysper"]):
        for n in rule.get("needs", []):
            want = n.get("match") or re.escape(n["tag"])
            if re.search(n["if"], text, re.I) and not any(re.fullmatch(r"(?i)(?:" + want + r")", t) for t in tags):
                say(f"Whysper wants [{n['tag']}] here" + (f" ({n['note']})" if n.get("note") else ""))
    return out


def whysper_file(project):
    """Where the Whysper upload is exported: AAC 256k, which Whysper plays as uploaded."""
    from .render import export_title
    return os.path.join(project, "build", "publish", f"{export_title(project)}.m4a")


class UploadError(Exception):
    pass


# Whysper's own API, as its site uses it: a Sanctum session (a CSRF cookie, then /auth/login), an
# upload straight to storage at an address the API hands out, then /tracks/upload/process, and a
# post that names the track. Booth saves the post as a draft, for you to look over and publish.

WHYSPER_API = os.environ.get("BOOTH_WHYSPER_API", "https://api.whysper.me/api").rstrip("/")
WHYSPER_SITE = os.environ.get("BOOTH_WHYSPER_URL", WHYSPER).rstrip("/")
WHYSPER_LOGIN_FILE = os.path.join(HOME, ".whysper_login")
WHYSPER_SESSION_FILE = os.path.join(HOME, ".whysper_session")
WHYSPER_SINGLE_MAX = 10 * 1024 * 1024        # the site sends bigger files in parts
VISIBILITIES = ("public", "members", "followers", "private")


def load_whysper_login():
    if not os.path.exists(WHYSPER_LOGIN_FILE):
        return None
    d = json.load(open(WHYSPER_LOGIN_FILE))
    return d if d.get("email") and d.get("password") else None


def save_whysper_login(email, password):
    fd = os.open(WHYSPER_LOGIN_FILE, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        json.dump({"email": email, "password": password}, f)
    os.chmod(WHYSPER_LOGIN_FILE, 0o600)


class NeedsCode(UploadError):
    """The account has two-factor sign-in: run again with the code from your authenticator."""


def whysper_tag(t):
    """A tag as Whysper keeps it: lowercase, dashes and underscores as spaces, no punctuation."""
    import unicodedata
    t = re.sub(r"[\s_-]+", " ", t.strip().lower())
    t = "".join(c for c in t if c in "& " or unicodedata.category(c)[0] in "LMN")
    return re.sub(r" {2,}", " ", t).strip()


WHYSPER_FLAIRS = ("audio", "script", "mega collab", "request", "general")


def whysper_payload(d, track_id, visibility="public"):
    """The body of POST /posts for this draft: tags and credits apart, the Soundgasm upload
    under "Also posted on", saved as a draft."""
    tags, credits = [], []
    for t in d["whysper_tags"]:
        m = re.match(r"(?i)\s*(voice|script|edit)\s*:(.*)$", t)
        if m:
            name = re.sub(r"(?i)^(?:@|u/)+", "", " ".join(m.group(2).split())).strip()[:50].strip()
            if name and {"role": m.group(1).lower(), "name": name} not in credits:
                credits.append({"role": m.group(1).lower(), "name": name})
            continue
        n = whysper_tag(t)[:100]
        if n and n not in tags:
            tags.append(n)
    body = rendered(d)["whysper_body"].strip()
    links = [{"url": d["soundgasm_url"], "name": None}] if d.get("soundgasm_url") else []
    return {"title": d["whysper_title"].strip(), "body": body or None, "links": links,
            "track_ids": [track_id], "tags": tags[:100], "credits": credits,
            "visibility": visibility if visibility in VISIBILITIES else "public", "draft": True}


def whysper_post_url(post, site=None):
    """The post's page (its editor, for a draft), the way Whysper's site links it."""
    site = site or WHYSPER_SITE
    if post.get("url"):
        u = post["url"] if post["url"].startswith("http") else site + post["url"]
    else:
        slug = (post.get("slug") or "")[:50].rstrip("-")
        u = f"{site}/p/{slug}-{post['id']}" if slug else f"{site}/p/{post['id']}"
    return u + ("?edit=1" if post.get("draft") and not post.get("scheduled_at") and "edit=" not in u else "")


class _Part:
    """A file, or a slice of one, read from disk for a PUT, reporting progress as it goes."""

    def __init__(self, path, start, size, on_read=None):
        self.fh = open(path, "rb")
        self.fh.seek(start)
        self.left, self.on_read = size, on_read

    def read(self, n=-1):
        n = self.left if n is None or n < 0 else min(n, self.left)
        chunk = self.fh.read(n) if n > 0 else b""
        self.left -= len(chunk)
        if chunk and self.on_read:
            self.on_read(len(chunk))
        if not chunk:
            self.fh.close()
        return chunk


class Whysper:
    """A signed-in session on Whysper's API (or a stand-in at BOOTH_WHYSPER_API, for tests). The
    session is kept in your library, readable only by you, so a two-factor code is needed only
    when Whysper asks you to sign in again."""

    def __init__(self, api=None, site=None, log=None, keep=True):
        self.api, self.site = (api or WHYSPER_API), (site or WHYSPER_SITE)
        self.jar = http.cookiejar.LWPCookieJar(WHYSPER_SESSION_FILE)
        if keep and os.path.exists(WHYSPER_SESSION_FILE):
            try:
                self.jar.load(ignore_discard=True, ignore_expires=False)
            except (OSError, http.cookiejar.LoadError):
                pass
        self.keep = keep
        self.op = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(self.jar))
        self.user = None
        self.log = log or (lambda msg: None)

    def _xsrf(self):
        c = next((c for c in self.jar if c.name == "XSRF-TOKEN"), None)
        return urllib.parse.unquote(c.value) if c else None

    def call(self, method, path, body=None, params=None, timeout=60, _retry=True):
        url = self.api + path + ("?" + urllib.parse.urlencode(params) if params else "")
        h = {"User-Agent": UA, "Accept": "application/json", "Origin": self.site, "Referer": self.site + "/"}
        data = None
        if body is not None:
            data, h["Content-Type"] = json.dumps(body).encode(), "application/json"
        if method != "GET" and path != "/sanctum/csrf-cookie":
            if not self._xsrf():
                self.call("GET", "/sanctum/csrf-cookie")
            h["X-XSRF-TOKEN"] = self._xsrf() or ""
        try:
            r = self.op.open(urllib.request.Request(url, data=data, method=method, headers=h), timeout=timeout)
            text = r.read().decode("utf-8", "replace")
        except urllib.error.HTTPError as e:
            raw = e.read().decode("utf-8", "replace")
            try:
                info = json.loads(raw)
            except ValueError:
                info = {}
            if e.code == 419 and _retry:          # the CSRF token ran out: get a fresh one, once
                self.call("GET", "/sanctum/csrf-cookie")
                return self.call(method, path, body, params, timeout, _retry=False)
            errs = info.get("errors") or {}
            msg = "; ".join(v[0] if isinstance(v, list) and v else str(v) for v in errs.values()) \
                or info.get("message") or info.get("code") or e.reason
            err = UploadError(f"Whysper answered {e.code}: {msg}")
            err.status, err.data = e.code, info
            raise err
        except (urllib.error.URLError, OSError) as e:
            raise UploadError(f"Couldn't reach Whysper: {getattr(e, 'reason', e)}")
        if self.keep:
            self._save()
        return json.loads(text) if text.strip() else {}

    def _save(self):
        fd = os.open(WHYSPER_SESSION_FILE, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        os.close(fd)
        self.jar.save(ignore_discard=True, ignore_expires=False)
        os.chmod(WHYSPER_SESSION_FILE, 0o600)

    def me(self):
        """Who's signed in, or None."""
        try:
            r = self.call("GET", "/me")
        except UploadError as e:
            if getattr(e, "status", None) in (401, 419):
                return None
            raise
        self.user = r.get("user", r) if isinstance(r, dict) else None
        return self.user

    def login(self, email, password, code=None):
        self.call("GET", "/sanctum/csrf-cookie")
        try:
            r = self.call("POST", "/auth/login", {"email": email, "password": password})
        except UploadError as e:
            if getattr(e, "status", None) == 422:
                raise UploadError("Whysper didn't accept that email and password.")
            raise
        if r.get("temp_2fa_token"):
            if not code:
                raise NeedsCode("Your Whysper account asks for a two-factor code: run again with the code "
                                "from your authenticator app.")
            self.call("POST", "/auth/2fa/verify", {"temp_2fa_token": r["temp_2fa_token"],
                                                   "code": str(code).strip(), "is_recovery": False})
        if not self.me():
            raise UploadError("Whysper signed you in, then didn't know who you were.")
        self.log(f"signed in to Whysper as {self.name()}")
        return self.user

    def ensure(self, login, code=None):
        """Use the kept session, or sign in again with the saved login."""
        if self.me():
            return self.user
        if not login:
            raise UploadError("no Whysper login saved: booth publish --whysper-login")
        return self.login(login["email"], login["password"], code)

    def name(self):
        u = self.user or {}
        return u.get("username") or u.get("name") or u.get("email") or "you"

    def default_visibility(self):
        v = ((self.user or {}).get("settings") or {}).get("post_defaults_visibility")
        return v if v in VISIBILITIES else "public"

    def _put(self, url, path, start, size, on_read=None):
        """PUT bytes to a storage address the API handed out. Nothing of yours but the audio goes
        there: no cookies, no login."""
        rq = urllib.request.Request(url, data=_Part(path, start, size, on_read), method="PUT",
                                    headers={"Content-Type": "application/octet-stream",
                                             "Content-Length": str(size)})
        for attempt in range(4):
            try:
                urllib.request.urlopen(rq, timeout=120 + size // 32768).read()
                return
            except urllib.error.HTTPError as e:
                if e.code not in (500, 502, 503, 504) or attempt == 3:
                    raise UploadError(f"Whysper's storage answered {e.code} {e.reason}.")
            except (urllib.error.URLError, OSError) as e:
                if attempt == 3:
                    raise UploadError(f"Couldn't reach Whysper's storage: {getattr(e, 'reason', e)}")
            time.sleep(2 ** attempt)
            rq = urllib.request.Request(url, data=_Part(path, start, size, on_read), method="PUT",
                                        headers={"Content-Type": "application/octet-stream",
                                                 "Content-Length": str(size)})

    def upload(self, path, on_progress=None):
        """Send the file to storage; returns its key."""
        size, sent = os.path.getsize(path), [0]

        def read(n):
            sent[0] += n
            if on_progress:
                on_progress(min(1.0, sent[0] / max(1, size)))
        if size <= WHYSPER_SINGLE_MAX:
            r = self.call("GET", "/tracks/upload/url")
            self._put(r["url"], path, 0, size, read)
            return r["key"]
        r = self.call("POST", "/tracks/upload/multipart", {"size": size})
        try:
            ps = int(r["part_size"])
            for i, u in enumerate(r["part_urls"]):
                self._put(u, path, i * ps, max(0, min(ps, size - i * ps)), read)
            self.call("POST", "/tracks/upload/multipart/complete", {"key": r["key"], "upload_id": r["upload_id"]})
        except UploadError:
            try:
                self.call("POST", "/tracks/upload/multipart/abort", {"key": r["key"], "upload_id": r["upload_id"]})
            except UploadError:
                pass
            raise
        return r["key"]

    def process(self, key, title, wait=1800, poll=5, on_phase=None):
        """Ask Whysper to make a track of the upload, and wait until it has; returns the track."""
        self.call("POST", "/tracks/upload/process", {"key": key, "title": title[:100]}, timeout=60)
        end, last = time.time() + wait, None
        while True:
            r = self.call("GET", "/tracks/upload/status", params={"key": key})
            if r.get("status") == "processed" and r.get("track"):
                return r["track"]
            if r.get("status") == "failed":
                raise UploadError("Whysper couldn't use the file" + (f" ({r['code']})" if r.get("code") else "") + ".")
            if r.get("phase") != last and on_phase:
                on_phase(r.get("phase"))
            last = r.get("phase")
            if time.time() > end:
                raise UploadError(f"Whysper was still processing the file after {wait // 60} minutes; "
                                  "it'll be in your tracks on Whysper when it's done.")
            time.sleep(poll)

    def draft(self, payload):
        """Save the post as a draft; returns Whysper's post."""
        return self.call("POST", "/posts", payload, timeout=60)["post"]

    def find_script(self, user_id, title, pages=25):
        """The writer's own post of the script on Whysper (published, flaired Script), matched by
        name: a fill's title often adds to the script's, like "(Long Version) Name"."""
        def key(t):
            return re.sub(r"[^a-z0-9]+", " ", t.lower()).strip()
        want, cur = key(title), None
        for _ in range(pages):
            r = self.call("GET", f"/users/{user_id}/posts", params={"cursor": cur} if cur else None)
            for p in r.get("posts", []):
                k = key(p.get("title") or "")
                if (k and (k in want or want in k) and "script" in (p.get("tags") or [])
                        and not p.get("draft") and not p.get("private")):
                    return p
            cur = r.get("next_cursor")
            if not cur:
                return None
        return None

    def link_script(self, post):
        """Link a fill to its script on Whysper, through the writer its Script credit names;
        returns the script's post, or None if the writer isn't on Whysper or hasn't posted it."""
        for c in post.get("credits") or []:
            uid = (c.get("user") or {}).get("id")
            if c.get("role") == "script" and uid:
                sc = self.find_script(uid, post.get("title") or "")
                if sc:
                    self.call("PATCH", f"/posts/{post['id']}", {"script_id": sc["id"]})
                    return sc
        return None


def offer_search_url(d):
    """Reddit's search for the writer's posts named like the script, to find the script offer
    (Booth can't search Reddit itself; this opens in your browser)."""
    head = re.match(r"^(?:\s*\[[^\]]*\])*([^\[]*)", d.get("script_title") or d["title"]).group(1)
    name = re.sub(r"\([^)]*\)", " ", head)
    name = " ".join(soundgasm_text(name).split())
    writer = d["vars"]["writer"]
    q = (f"author:{writer} " if writer and not d.get("ao3_work") else "") + name
    return "https://www.reddit.com/search/?" + urllib.parse.urlencode({"q": q, "type": "posts"})


OFFER_RE = re.compile(r"^https://(?:www\.|old\.|new\.)?reddit\.com/r/\w+/comments/\w+")


def reddit_submit_urls(d):
    """Reddit's submit page, one per subreddit, with the title and Soundgasm link filled in
    (its submit page prefills only those two; the body goes on the clipboard)."""
    if not d.get("soundgasm_url"):
        return []
    q = urllib.parse.urlencode({"url": d["soundgasm_url"], "title": d["reddit_title"]})
    blocked = {p["sub"].lower() for p in reddit_problems(d) if p["blocking"]}
    subs = [s.strip().removeprefix("r/").strip("/") for s in d["subreddits"] if s.strip()]
    if blocked and all(s.lower() in blocked for s in subs):
        return []
    subs = [s for s in subs if s.lower() not in blocked]
    return [f"https://www.reddit.com/r/{s}/submit?{q}" for s in subs] or [f"https://www.reddit.com/submit?{q}"]


# soundgasm ------------------------------------------------------------------

LOGIN_FILE = os.path.join(HOME, ".soundgasm_login")


def load_login():
    if not os.path.exists(LOGIN_FILE):
        return None
    d = json.load(open(LOGIN_FILE))
    return d if d.get("username") and d.get("password") else None


def save_login(username, password):
    fd = os.open(LOGIN_FILE, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        json.dump({"username": username, "password": password}, f)
    os.chmod(LOGIN_FILE, 0o600)


class _Forms(HTMLParser):
    """Every <form> on a page with its fields (inputs, textareas, selects)."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.forms, self._f, self._ta, self._sel = [], None, None, None

    def handle_starttag(self, tag, attrs):
        a = {k: (v if v is not None else "") for k, v in attrs}
        if tag == "form":
            self._f = {"action": a.get("action", ""), "method": a.get("method", "get").lower(),
                       "enctype": a.get("enctype", ""), "fields": []}
            self.forms.append(self._f)
        elif self._f is None:
            return
        elif tag == "input":
            self._f["fields"].append(dict(a, tag="input", type=a.get("type", "text").lower()))
        elif tag == "textarea":
            self._ta = dict(a, tag="textarea", type="textarea", value="")
            self._f["fields"].append(self._ta)
        elif tag == "select":
            self._sel = dict(a, tag="select", type="select", value=None, options=[])
            self._f["fields"].append(self._sel)
        elif tag == "option" and self._sel is not None:
            self._sel["options"].append(a.get("value", ""))
            if "selected" in a or self._sel["value"] is None:
                self._sel["value"] = a.get("value", "")
        elif tag == "button" and a.get("name"):
            self._f["fields"].append(dict(a, tag="button", type=a.get("type", "submit").lower()))

    def handle_data(self, data):
        if self._ta is not None:
            self._ta["value"] += data

    def handle_endtag(self, tag):
        if tag == "form":
            self._f = None
        elif tag == "textarea":
            self._ta = None
        elif tag == "select":
            self._sel = None


def parse_forms(page):
    p = _Forms()
    p.feed(page)
    return p.forms


def upload_plan(page):
    """Find Soundgasm's upload form and decide what goes in each field. Refuses (rather than
    guessing) when the form asks for something Booth doesn't know how to answer."""
    forms = [f for f in parse_forms(page) if any(x["type"] == "file" for x in f["fields"])]
    if not forms:
        raise UploadError("Soundgasm's upload page has no upload form (logged out, or the page changed).")
    f = forms[0]
    plan = {"action": f["action"], "file": None, "title": None, "description": None, "fixed": [],
            "accept": "", "title_max": None, "description_max": None}
    unknown = []
    for x in f["fields"]:
        name, t = x.get("name"), x["type"]
        if not name:
            continue
        if t == "file":
            plan["file"], plan["accept"] = name, x.get("accept", "")
        elif t in ("hidden",):
            plan["fixed"].append((name, x.get("value", "")))
        elif t in ("submit", "button", "image"):
            if not any(n == name for n, _ in plan["fixed"]):
                plan["fixed"].append((name, x.get("value", "")))
        elif re.search(r"title", name, re.I) and t in ("text", "textarea") and not plan["title"]:
            plan["title"] = name
            plan["title_max"] = int(x["maxlength"]) if x.get("maxlength", "").isdigit() else None
        elif re.search(r"desc", name, re.I) and t in ("text", "textarea"):
            plan["description"] = name
            plan["description_max"] = int(x["maxlength"]) if x.get("maxlength", "").isdigit() else None
        elif t == "select":
            plan["fixed"].append((name, x.get("value") or ""))
        elif t == "checkbox" and re.search(r"private|unlisted", name, re.I):
            plan["private"] = (name, x.get("value", "on"))      # sent only for a private upload
        elif t in ("checkbox", "radio"):
            if "required" in x:
                unknown.append(f"{name} ({t}, required)")
            elif "checked" in x:
                plan["fixed"].append((name, x.get("value", "on")))
        elif "required" in x:
            unknown.append(f"{name} ({t}, required)")
    if not plan["title"]:
        unknown.append("(no title field)")
    if unknown:
        raise UploadError("Soundgasm's upload form asks for things Booth doesn't fill in: "
                          + ", ".join(unknown) + ". Upload this one by hand, and tell Booth's maintainer.")
    return plan


class _Body:
    """A multipart/form-data body streamed from disk, reporting progress as it's read."""

    def __init__(self, fields, file_field, path, filename, ctype, on_progress=None):
        self.boundary = "----booth" + os.urandom(12).hex()
        b = self.boundary
        head = b"".join(
            f'--{b}\r\nContent-Disposition: form-data; name="{n}"\r\n\r\n'.encode() + v.encode() + b"\r\n"
            for n, v in fields)
        head += (f'--{b}\r\nContent-Disposition: form-data; name="{file_field}"; filename="{filename}"\r\n'
                 f"Content-Type: {ctype}\r\n\r\n").encode()
        self.parts = [head, path, f"\r\n--{b}--\r\n".encode()]
        self.size = os.path.getsize(path)
        self.length = len(head) + self.size + len(self.parts[2])
        self.on_progress, self.sent = on_progress, 0
        self._i, self._fh = 0, None

    def read(self, n=-1):
        n = 1 << 16 if n is None or n < 0 else n
        while self._i < len(self.parts):
            p = self.parts[self._i]
            if isinstance(p, bytes):
                self._i += 1
                if p:
                    return p
                continue
            if self._fh is None:
                self._fh = open(p, "rb")
            chunk = self._fh.read(n)
            if chunk:
                self.sent += len(chunk)
                if self.on_progress:
                    self.on_progress(self.sent / max(1, self.size))
                return chunk
            self._fh.close()
            self._fh, self._i = None, self._i + 1
        return b""


class Soundgasm:
    """A logged-in session on Soundgasm (or a stand-in at BOOTH_SOUNDGASM_URL, for tests)."""

    def __init__(self, base=SOUNDGASM, log=None):
        self.base = base
        self.jar = http.cookiejar.CookieJar()
        self.op = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(self.jar))
        self.user = None
        self.log = log or (lambda msg: None)
        self.confirmed = False           # Soundgasm said the last upload went through

    def _open(self, rq, timeout):
        try:
            r = self.op.open(rq, timeout=timeout)
            return r.geturl(), r.read().decode("utf-8", "replace")
        except urllib.error.HTTPError as e:
            raise UploadError(f"Soundgasm answered {e.code} {e.reason}.")
        except (urllib.error.URLError, OSError) as e:
            raise UploadError(f"Couldn't reach Soundgasm: {getattr(e, 'reason', e)}")

    def _get(self, path):
        return self._open(urllib.request.Request(self.base + path, headers={"User-Agent": UA}), 30)

    def _post(self, path, data, headers, timeout=60):
        """POST to a path on Soundgasm itself: a form's action may name another host, but your
        login and audio only ever go to Soundgasm."""
        url = self.base + (urllib.parse.urlparse(path).path or "/")
        return self._open(urllib.request.Request(url, data=data, method="POST",
                                                 headers=dict(headers, **{"User-Agent": UA})), timeout)

    def login(self, username, password):
        url, page = self._get("/login")
        f = next((f for f in parse_forms(page) if any(x.get("type") == "password" for x in f["fields"])), None)
        if f is None:
            raise UploadError("Soundgasm's login page has changed; log in by hand.")
        data = [(x["name"], x.get("value", "")) for x in f["fields"]
                if x.get("name") and x["type"] in ("hidden", "submit")]
        data += [("username", username), ("password", password)]
        self._post(f["action"] or "/login", urllib.parse.urlencode(data).encode(),
                   {"Content-Type": "application/x-www-form-urlencoded", "Referer": url})
        url, page = self._get("/upload")
        if "/login" in urllib.parse.urlparse(url).path or 'type="password"' in page:
            raise UploadError("Soundgasm didn't accept that username and password.")
        self.user = username
        self.log(f"logged in as {username}")
        return page

    def upload(self, path, title, description, upload_page=None, on_progress=None, private=False):
        """Send the file. Soundgasm takes a few minutes to process an upload before it shows up on
        your profile, so this returns as soon as Soundgasm has taken it (where it sent us next);
        find() waits for the page. Raises UploadError if Soundgasm turned it down."""
        page = upload_page or self._get("/upload")[1]
        plan = upload_plan(page)
        wide = "".join(sorted({c for c in title + description if ord(c) > 0xFFFF}))
        if wide:
            raise UploadError(f"Soundgasm drops uploads with emoji in them without saying so: take out {wide}")
        title_max = min(plan["title_max"] or SOUNDGASM_TITLE_MAX, SOUNDGASM_TITLE_MAX)
        if len(title) > title_max:
            raise UploadError(f"The title is {len(title)} characters; Soundgasm takes at most {title_max}.")
        if plan["description_max"] and len(description) > plan["description_max"]:
            raise UploadError(f"The description is {len(description)} characters; "
                              f"Soundgasm takes at most {plan['description_max']}.")
        fields = list(plan["fixed"]) + [(plan["title"], title)]
        if private:
            if not plan.get("private"):
                raise UploadError("Soundgasm's upload form has no private box, so Booth didn't upload it.")
            fields.append(plan["private"])
        if plan["description"]:
            fields.append((plan["description"], description))
        ext = os.path.splitext(path)[1].lower()
        ctype = {".mp3": "audio/mpeg", ".m4a": "audio/mp4"}.get(ext, "application/octet-stream")
        body = _Body(fields, plan["file"], path, os.path.basename(path), ctype, on_progress)
        self.log(f"uploading {os.path.basename(path)} ({os.path.getsize(path)} bytes) as "
                 f"{plan['file']}; title {len(title)} characters, description {len(description)}")
        url, after = self._post(plan["action"] or "/upload", body, {"Content-Type": f"multipart/form-data; boundary={body.boundary}",
                                               "Content-Length": str(body.length),
                                               "Referer": self.base + "/upload"}, timeout=600)
        new = _new_text(page, after)
        said = " ".join(new)
        self.confirmed = bool(re.search(r"success", said, re.I))
        self.log(f"Soundgasm took the upload to {url}" + (f"; the page says: {said[:500]}" if said else ""))
        why = [t for t in new if REFUSED.search(t)]
        if why and urllib.parse.urlparse(url).path.rstrip("/").endswith("/upload") and \
                any(x["type"] == "file" for f in parse_forms(after) for x in f["fields"]):
            # the form came back with a complaint (and what we'd typed in it, which isn't the reason)
            raise UploadError("Soundgasm didn't take the upload: " + " ".join(why)[:300])
        return url

    def sounds(self):
        """Links to this account's sounds, newest first (not the links under them, such as /setPrivate)."""
        _, page = self._get(f"/u/{urllib.parse.quote(self.user)}")
        pre = f"/u/{self.user}/"
        out = []
        for h in re.findall(r"""href\s*=\s*["']([^"']+)["']""", page):
            p = urllib.parse.urlparse(urllib.parse.urljoin(self.base + "/", h)).path.rstrip("/")
            if p.startswith(pre) and p[len(pre):] and "/" not in p[len(pre):] and p not in out:
                out.append(p)
        return out

    def find(self, title, before=None, landed="", wait=0, poll=None, on_wait=None):
        """The sound's page on your profile: where the upload landed, else the newest sound named
        like `title` (just after an upload, one that wasn't there before: another upload may land
        meanwhile, so a sound that's merely new isn't taken for this one). Soundgasm takes
        a few minutes to process an upload, so this looks again every `poll` seconds for up to
        `wait` seconds. None if it isn't there yet."""
        p = urllib.parse.urlparse(landed).path.rstrip("/")
        pre = f"/u/{self.user}/"
        if before is not None and p.startswith(pre) and "/" not in p[len(pre):] and p not in before:
            return self.base + p
        want = _key(title)[:40]
        poll = poll or max(0.05, min(15.0, wait / 20))
        t0 = time.time()
        while True:
            have = self.sounds()
            named = [s for s in have if _key(s.rsplit("/", 1)[-1])[:40] == want]
            hit = next((s for s in named if before is None or s not in before), None)
            if hit:
                self.log(f"found {self.base + hit} after {time.time() - t0:.0f} s")
                return self.base + hit
            left = wait - (time.time() - t0)
            if left <= 0:
                self.log(f"not on the profile yet after {time.time() - t0:.0f} s")
                return None
            if on_wait:
                on_wait(min(1.0, (time.time() - t0) / wait) if wait else 1.0)
            time.sleep(min(poll, left))


# Words in what Soundgasm newly shows after an upload that mean it was turned down.
REFUSED = re.compile(r"not allowed|not permitted|did ?n[o']t|exceed|larger than|too (large|big|long)|invalid|"
                     r"error|fail|could ?n[o']t|unable|required|must|missing|banned|forbidden", re.I)


def upload_lock():
    """Held while uploading: Soundgasm silently dropped the second of two uploads sent at once."""
    import fcntl
    f = open(os.path.join(HOME, ".soundgasm_upload.lock"), "w")
    fcntl.flock(f, fcntl.LOCK_EX)
    return f


def _key(s):
    """A title or a page's name as letters and digits, to tell whether they name the same sound."""
    return re.sub(r"[^a-z0-9]", "", s.lower())


def _texts(page):
    page = re.sub(r"(?is)<(script|style)\b.*?</\1>", " ", page)
    return [t for t in (re.sub(r"\s+", " ", html.unescape(x)).strip() for x in re.split(r"<[^>]+>", page)) if t]


def _new_text(before, after):
    """The bits of text on `after` that weren't on `before`: what a page says about a form just sent."""
    seen = set(_texts(before))
    return [t for t in _texts(after) if t not in seen]


def audio_for(project, accept="", artist=None, log=print, fmt=None):
    """The file to upload: the mastered export (mp3 unless the form only takes m4a, or `fmt`)."""
    from .render import export_master, export_title
    a = accept.lower()
    fmt = fmt or ("m4a" if a and "mp3" not in a and "mpeg" not in a and ("m4a" in a or "mp4" in a) else "mp3")
    dest = os.path.join(project, "build", "publish", f"{export_title(project)}.{fmt}")
    src = os.path.join(project, "build", "premix.flac")
    if not os.path.exists(src):
        raise SystemExit("no mix yet: run Build & Master first")
    if not os.path.exists(dest) or os.path.getmtime(dest) < os.path.getmtime(src):
        os.makedirs(os.path.dirname(dest), exist_ok=True)
        export_master(project, dest, artist=artist, log=log)
    return dest
