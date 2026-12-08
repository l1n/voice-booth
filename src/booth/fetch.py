"""Fetch a script into a project. Handles scriptbin.works' content gate (POST agree),
then extracts the script + instructions from the page HTML."""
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
    os.makedirs(project, exist_ok=True)
    if re.match(r"^https?://", url_or_path):
        html = fetch_url(url_or_path)
        open(os.path.join(project, "source.html"), "w", encoding="utf-8").write(html)
        from .scriptbin_extract import Grab, clean
        g = Grab(); g.feed(html)
        if "script" not in g.sections:
            # not a scriptbin page: fall back to visible text
            raise SystemExit("could not find a script body on that page")
        for part, chunks in g.sections.items():
            open(os.path.join(project, part + ".md"), "w", encoding="utf-8").write(clean("".join(chunks)))
        src = url_or_path
    else:
        text = open(url_or_path, encoding="utf-8").read()
        open(os.path.join(project, "script.md"), "w", encoding="utf-8").write(text)
        src = os.path.abspath(url_or_path)
    import json, time
    json.dump({"source": src, "imported": time.strftime("%Y-%m-%d %H:%M:%S")},
              open(os.path.join(project, "project.json"), "w"), indent=1)
    return project
