"""Map script SFX cues to a small set of sound roles.

Each role is sourced once (one clip), so a bed stays coherent as it evolves; cues pick
roles + a playback rate (tempo) and the renderer layers/loops/trims them. Queries are
short on purpose: Freesound's text search ANDs every term.

The built-in roles cover everyday foley. Add your own, or override these, in
`sfxroles.local.json` at the repo root (git-ignored), or a file named by $BOOTH_SFXROLES:

    {
      "roles": {"chime": {"q": ["wind chime", "chimes"], "kind": "oneshot",
                          "dur": [1, 20], "maxlen": 5.0, "gain": -12}},
      "rules": [{"match": "chime", "layers": [{"role": "chime"}]}],
      "stop":  "the wind dies down"
    }

(`sfxroles.local.json` lives with your projects: the repo in a checkout, ~/Documents/Booth for the
standalone app.) A rule's `match` is a regex searched in the lower-cased cue; each layer's `rate` is a
number or "tempo" (from words like slow / faster / fast in the cue), and a layer with
`unless` is left out when that regex also matches. Local rules are tried before the
built-in ones and the first rule that matches wins. `stop` adds stop markers: a looping
bed runs until the next cue or a stop marker.
"""
import json, os, re

from .paths import HOME

BUILTIN_ROLES = {
    # name        queries (tried in order)                            kind      dur range   maxlen gain_db
    "door_steps": dict(q=["door open footsteps", "steps door", "door open"], kind="oneshot", dur=(2, 15), maxlen=7.0, gain=-6),
    "undress":    dict(q=["undressing", "clothes rustle", "clothing foley"], kind="oneshot", dur=(2, 45), maxlen=6.0, gain=-9),
    "sheets":     dict(q=["bed sheets", "sheets rustle", "duvet"], kind="oneshot", dur=(1.5, 45), maxlen=5.0, gain=-9),
    "bed_move":   dict(q=["bed movement", "duvet", "blanket rustle"], kind="oneshot", dur=(1, 30), maxlen=4.0, gain=-10),
    "rub":        dict(q=["fabric rubbing", "blanket rustle", "bed sheets"], kind="loop", dur=(4, 60), gain=-13),
    "bed_squeak": dict(q=["bed squeak", "squeaking bed", "bed creak"], kind="loop", dur=(4, 60), gain=-16),
    "rain":       dict(q=["rain window", "rain indoors", "rain"], kind="loop", dur=(8, 180), gain=-18),
    "fireplace":  dict(q=["fireplace crackle", "fire crackling", "campfire"], kind="loop", dur=(8, 180), gain=-18),
    "cafe":       dict(q=["cafe ambience", "coffee shop", "restaurant ambience"], kind="loop", dur=(8, 180), gain=-20),
}

BUILTIN_RULES = [
    {"match": r"door|footstep", "layers": [{"role": "door_steps"}]},
    {"match": r"undress|clothes|clothing", "layers": [{"role": "undress"}]},
    {"match": r"\brain(ing|fall)?\b", "layers": [{"role": "rain"}]},
    {"match": r"fireplace|campfire|crackl", "layers": [{"role": "fireplace"}]},
    {"match": r"\bcaf[eé]\b|coffee shop", "layers": [{"role": "cafe"}]},
    {"match": r"rub", "layers": [{"role": "rub", "rate": "tempo"}]},
    {"match": r"rustl|sheet", "layers": [{"role": "sheets"}]},
    {"match": r"adjust", "layers": [{"role": "bed_move"}]},
]

BUILTIN_STOP = r"catching breath|stops moving"


def _local():
    p = os.environ.get("BOOTH_SFXROLES") or os.path.join(HOME, "sfxroles.local.json")
    if not os.path.exists(p):
        return {}
    try:
        d = json.load(open(p))
    except ValueError as e:
        raise SystemExit(f"{p}: {e}")
    return d


_L = _local()
ROLES = {**BUILTIN_ROLES, **_L.get("roles", {})}
RULES = list(_L.get("rules", [])) + BUILTIN_RULES
STOP_RE = re.compile("|".join(s for s in (BUILTIN_STOP, _L.get("stop")) if s), re.I)
for _r in RULES:
    for _l in _r["layers"]:
        if _l["role"] not in ROLES:
            raise SystemExit(f"SFX rule {_r['match']!r} uses unknown role {_l['role']!r}")


def speed(t):
    if "speeding" in t:
        return 1.1
    if "faster" in t:
        return 1.25
    if re.search(r"\bfast\b", t):
        return 1.4
    if re.search(r"slow|tentative", t):
        return 0.85
    return 1.0


def roles_for(text):
    """-> [(role, rate)] for one cue string ([] if it isn't something we source)."""
    t = text.lower()
    for rule in RULES:
        if re.search(rule["match"], t):
            out = []
            for l in rule["layers"]:
                if l.get("unless") and re.search(l["unless"], t):
                    continue
                rate = l.get("rate", 1.0)
                out.append((l["role"], speed(t) if rate == "tempo" else float(rate)))
            return out
    return []
