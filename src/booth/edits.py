"""User edits from the review editor, stored in <project>/edits.json.

Every edit is anchored to the *source* audio (session id + seconds in that session's
recording), so it survives rebuilds, retake changes and other edits:

  {"id", "op": "cut",  "sid", "t0", "t1"}                 remove this audio
  {"id", "op": "fx",   "sid", "t0", "t1", "fx": name}      apply an effect (render.FX)
  {"id", "op": "text", "sid", "t0", "t1", "text": "..."}   transcript correction (display only)
  {"id", "op": "outro", "sid", "t"} | {"op": "outro", "at": "end"} | {"op": "outro", "at": "off"}
"""
import json, os


def path(project):
    return os.path.join(project, "edits.json")


def load(project):
    p = path(project)
    if not os.path.exists(p):
        return []
    try:
        return json.load(open(p)).get("ops", [])
    except Exception:
        return []


def of(ops, kind):
    return [o for o in ops if o.get("op") == kind]


def by_session(ops, kind, sid_to_index):
    """{session index: [(t0, t1, op), ...]} for ops of one kind, merged where they overlap (cuts)."""
    out = {}
    for o in of(ops, kind):
        si = sid_to_index.get(o.get("sid"))
        if si is None or o.get("t1", 0) <= o.get("t0", 0):
            continue
        out.setdefault(si, []).append((float(o["t0"]), float(o["t1"]), o))
    for si in out:
        out[si].sort(key=lambda r: r[0])
    return out


def subtract(spans, cuts):
    """Remove cut ranges from keep spans. Returns a list of ("keep"|"cut", a, b) in time order,
    where "cut" entries are the parts of the spans that were removed."""
    out = []
    for a, b in spans:
        cur = a
        for c0, c1, _ in cuts:
            if c1 <= cur or c0 >= b:
                continue
            if c0 > cur:
                out.append(("keep", cur, c0))
            out.append(("cut", max(cur, c0), min(b, c1)))
            cur = max(cur, c1)
        if b - cur > 0.02:
            out.append(("keep", cur, b))
    return out
