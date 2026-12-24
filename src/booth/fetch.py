"""Fetch a script into a project. Handles scriptbin.works' content gate (POST agree),
then extracts the script + instructions from the page HTML. Works on AO3 go through ao3.py."""
import os, re, sys, urllib.parse, urllib.request, http.cookiejar

UA = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) voice-booth/1.0"


def _opener():
    cj = http.cookiejar.CookieJar()
    op = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(cj))
    op.addheaders = [("User-Agent", UA)]
    return op


def fetch_url(url):
    op = _opener()
    r = op.open(url, timeout=30)
    final = r.geturl()
    body = r.read().decode("utf-8", "replace")
    # scriptbin content gate -> POST agree to the gate URL, then re-GET the script
    if "agree-terms" in final or "Terms of access" in body:
        tok = re.search(r'name="__RequestVerificationToken"[^>]*value="([^"]+)"', body)
        if tok:
            data = urllib.parse.urlencode({"__RequestVerificationToken": tok.group(1),
                                           "agree": "Agree"}).encode()
            req = urllib.request.Request(final, data=data, headers={"Referer": final})
            op.open(req, timeout=30).read()
            body = op.open(url, timeout=30).read().decode("utf-8", "replace")
    return body


def import_script(url_or_path, project):
    import json, time
    from . import ao3
    meta, files = {}, {}
    if re.match(r"^https?://", url_or_path):
        src = url_or_path
        page = ao3.fetch(src) if ao3.is_ao3(src) else fetch_url(src)
        fic = ao3.is_ao3(src)
    else:
        src = os.path.abspath(url_or_path)
        page = open(url_or_path, encoding="utf-8", errors="replace").read()
        fic = src.lower().endswith((".html", ".htm", ".xhtml"))
    if fic:
        got = ao3.parse_page(page)
        if not got:
            raise SystemExit("could not find a work's text on that AO3 page" if src.startswith("http") else
                             "that HTML file isn't a work saved from AO3 (use Download \u25b8 HTML on the work's page)")
        work, files["instructions.md"], files["script.md"] = got
        files["source.html"] = page
        meta = {"kind": "podfic", "work": work}
        src = work["url"] or src
    elif src.startswith("http"):
        from .scriptbin_extract import Grab, clean
        g = Grab(); g.feed(page)
        if "script" not in g.sections:
            # not a scriptbin page: fall back to visible text
            raise SystemExit("could not find a script body on that page")
        files = {part + ".md": clean("".join(chunks)) for part, chunks in g.sections.items()}
        files["source.html"] = page
    else:
        files["script.md"] = page
    os.makedirs(project, exist_ok=True)
    for name, text in files.items():
        open(os.path.join(project, name), "w", encoding="utf-8").write(text)
    json.dump({"source": src, "imported": time.strftime("%Y-%m-%d %H:%M:%S"), **meta},
              open(os.path.join(project, "project.json"), "w"), indent=1)
    return project
