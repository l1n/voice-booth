"""Source SFX from the Freesound API (token auth) and pick a clip per cue.

Freesound's robots.txt blocks crawlers from /apiv2/; this is not crawling but the
documented token API, used with the user's own API key for their own project. Only
the sanctioned search + preview-download endpoints are called. Previews (hq mp3) do
not need OAuth, which is plenty for foley beds under dialogue; original-quality
downloads (OAuth) are out of scope here.

Get a token at https://freesound.org/apiv2/apply/ and pass it in, or put it in
<project>/.freesound_key or $FREESOUND_TOKEN.
"""
import json, os, re, time, urllib.parse, urllib.request

API = "https://freesound.org/apiv2"

def find_token(project=None, token=None):
    if token:
        return token
    if os.environ.get("FREESOUND_TOKEN"):
        return os.environ["FREESOUND_TOKEN"].strip()
    root = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    for p in ([os.path.join(project, ".freesound_key")] if project else []) + \
             [os.path.join(root, ".freesound_key")]:
        if os.path.exists(p):
            return open(p).read().strip()
    return None


def _get(url, token):
    req = urllib.request.Request(url, headers={"Authorization": f"Token {token}",
                                               "User-Agent": "voice-booth/1.0 (personal)"})
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.load(r)


def search(query, token, max_results=8, dur=(0.3, 30.0), allow_nc=False):
    lic = ['"Creative Commons 0"', '"Attribution"'] + (['"Attribution NonCommercial"'] if allow_nc else [])
    flt = f'duration:[{dur[0]} TO {dur[1]}] license:(' + " OR ".join(lic) + ')'
    params = {"query": query, "filter": flt, "page_size": max_results,
              "fields": "id,name,username,license,duration,previews,avg_rating,num_downloads,tags,url",
              "sort": "score"}
    data = _get(f"{API}/search/text/?" + urllib.parse.urlencode(params), token)
    out = []
    for rank, r in enumerate(data.get("results", [])):
        L = (r.get("license") or "").lower()
        if "-nc" in L and not allow_nc:
            continue
        out.append({**r, "rank": rank, "cc0": ("zero" in L or "publicdomain" in L), "nc": "-nc" in L})
    return out


def pick(cands, want_dur, loop=False):
    """Blend Freesound relevance rank, length fit, rating, popularity; small CC0 bonus.
    Beds (loops) prefer longer clips so the repetition is less audible."""
    n = max(len(cands), 1)
    def score(c):
        d = c.get("duration", 0) or 0.01
        fit = min(1.0, d / 12.0) if loop else min(d, want_dur) / max(d, want_dur)
        rel = 1.0 - c.get("rank", 0) / n
        rating = (c.get("avg_rating") or 0) / 5.0
        pop = min((c.get("num_downloads") or 0) / 500.0, 1.0)
        return 0.40 * rel + 0.25 * fit + 0.20 * rating + 0.15 * pop + (0.08 if c.get("cc0") else 0.0)
    return sorted(cands, key=score, reverse=True)


def preview_url(c):
    pv = c.get("previews", {})
    return pv.get("preview-hq-mp3") or pv.get("preview-lq-mp3")


def download(url, token, dest):
    req = urllib.request.Request(url, headers={"Authorization": f"Token {token}",
                                               "User-Agent": "voice-booth/1.0 (personal)"})
    with urllib.request.urlopen(req, timeout=60) as r, open(dest, "wb") as f:
        f.write(r.read())
    return dest


def _audition_loops(project, outdir, role, ranked, token, log, k=3):
    """Download the top-k loop candidates, measure how evenly each plays, and reorder:
    steady clips first (a bed with one big splat every cycle sounds wrong)."""
    from .render import _load_clip, steadiness
    scored = []
    for i, c in enumerate(ranked[:k]):
        pu = preview_url(c)
        if not pu:
            continue
        dest = os.path.join(outdir, f"{role}-{c['id']}.mp3")
        try:
            if not os.path.exists(dest):
                download(pu, token, dest)
                time.sleep(0.2)
            st = steadiness(_load_clip(dest))
        except Exception as e:
            log(f"  {role}: audition {c['id']} failed: {e}")
            continue
        c["steadiness"] = round(st, 2)
        scored.append((0.55 * st + 0.45 * (1 - i / k), c))
    scored.sort(key=lambda t: -t[0])
    picked = [c for _, c in scored]
    if picked:
        log(f"  {role}: auditioned " + ", ".join(f"{c['name'][:24]!r} steady={c['steadiness']}" for c in picked))
    return picked + [c for c in ranked if c not in picked]


def resolve_roles(project, plan, token, log=print, per_query=8, allow_nc=False):
    """Source one clip per sound role used by the plan (query chain per role).
    Writes <project>/assets/sfx/<role>-<id>.mp3 and build/sfx.json {sources, credits}."""
    from .sfxroles import ROLES
    outdir = os.path.join(project, "assets", "sfx")
    os.makedirs(outdir, exist_ok=True)
    roles = []
    for pl in plan:
        if pl["role"] not in roles:
            roles.append(pl["role"])
    sources = {}
    for role in roles:
        spec = ROLES[role]
        cands, seen = [], set()
        for qi, q in enumerate(spec["q"]):
            try:
                res = search(q, token, max_results=per_query, dur=spec["dur"], allow_nc=allow_nc)
            except Exception as e:
                log(f"  {role}: search {q!r} failed: {e}")
                continue
            for c in res:
                if c["id"] in seen:
                    continue
                seen.add(c["id"])
                c["rank"] = qi * per_query + c["rank"]
                c["query"] = q
                cands.append(c)
            if len(cands) >= per_query:
                break
        loop = spec["kind"] == "loop"
        best = pick(cands, spec.get("maxlen", 20.0), loop=loop)
        if loop and best:
            best = _audition_loops(project, outdir, role, best, token, log)
        chosen = None
        for c in best:
            pu = preview_url(c)
            if not pu:
                continue
            dest = os.path.join(outdir, f"{role}-{c['id']}.mp3")
            if not os.path.exists(dest):
                try:
                    download(pu, token, dest)
                    time.sleep(0.2)
                except Exception as e:
                    log(f"  {role}: download {c['id']} failed: {e}")
                    continue
            chosen = {"role": role, "query": c["query"], "file": os.path.relpath(dest, project),
                      "fs_id": c["id"], "name": c["name"], "user": c["username"],
                      "license": c.get("license"), "url": c.get("url"), "duration": c.get("duration"),
                      "alts": [{"fs_id": x["id"], "name": x["name"], "user": x["username"],
                                "license": x.get("license"), "url": x.get("url"),
                                "duration": x.get("duration"), "preview": preview_url(x)}
                               for x in best[:6]]}
            break
        sources[role] = chosen
        if chosen:
            lic = "CC0" if "zero" in (chosen["license"] or "") else "CC-BY"
            log(f"  {role:11} <- [{chosen['fs_id']}] {chosen['name'][:44]!r} by {chosen['user']} "
                f"({chosen['duration']:.0f}s, {lic}, via {chosen['query']!r})")
        else:
            log(f"  {role:11} <- nothing usable (tried {spec['q']})")
    credits = sorted({(v["fs_id"], v["name"], v["user"], v["license"], v["url"])
                      for v in sources.values() if v})
    os.makedirs(os.path.join(project, "build"), exist_ok=True)
    write_credits(project, sources)
    json.dump({"sources": sources,
               "credits": [dict(zip(("fs_id", "name", "user", "license", "url"), c)) for c in credits]},
              open(os.path.join(project, "build", "sfx.json"), "w"), indent=1)
    return sources


def _lic_name(url):
    u = (url or "").lower()
    if "zero" in u or "publicdomain" in u:
        return "CC0"
    m = re.search(r"licenses/([a-z-]+)/([\d.]+)", u)
    return f"CC {m.group(1).upper()} {m.group(2)}" if m else (url or "?")


def write_credits(project, sources):
    """Plain-text credits for the post description. CC-BY requires attribution;
    CC0 doesn't, but crediting is good manners, so both are listed."""
    req = [v for v in sources.values() if v and "zero" not in (v["license"] or "")]
    opt = [v for v in sources.values() if v and "zero" in (v["license"] or "")]
    lines = ["SFX from Freesound.org:"]
    for v in req + opt:
        lines.append(f'- "{v["name"]}" by {v["user"]} ({_lic_name(v["license"])}) {v["url"]}')
    path = os.path.join(project, "build", "credits.txt")
    open(path, "w").write("\n".join(lines) + "\n")
    return path
