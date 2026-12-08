"""Align ASR words to the script, split into takes, resolve "last take wins".

Model: a path through script positions. State j = number of script words already
consumed (the next expected word is j). For each ASR word the performer either
  - says script word j (match; cost = 1 - fuzzy similarity),
  - says something unscripted (ad-lib, sigh transcribed as "oh", stutter; INS),
and between ASR words the position may
  - skip forward (ASR missed words / a line was skipped; DEL per word, capped at FWD),
  - jump backward (a retake). Expensive normally (BACK), cheap right after a clap
    or manual marker (BACK_CLAP), and free-ish across separate recording sessions.
Short stutters stay insertions; restarting >= ~5 words back becomes a retake even
without a clap. Deliberate repetitions in the script ("Go back to sleep. Go back to
sleep.") align sequentially at zero cost, so they are never collapsed.
"""
import numpy as np
from rapidfuzz import fuzz
from rapidfuzz.process import cdist

from .script import norm_word

INS = 0.9
DEL = 0.75
FWD = 6.0
BACK = 4.0
BACK_WEAK = 2.0
BACK_CLAP = 0.3
START = 1.5          # starting a session somewhere other than the script start
GOOD = 0.25          # match cost at or below this counts as a confident word


def _prefix_min_excl(a):
    run = np.minimum.accumulate(a)
    is_new = np.r_[True, a[1:] < run[:-1]]
    pos = np.maximum.accumulate(np.where(is_new, np.arange(len(a)), 0))
    return np.r_[np.inf, run[:-1]], np.r_[0, pos[:-1]]


def _suffix_min_excl(a):
    n = len(a)
    v, arg = _prefix_min_excl(a[::-1])
    return v[::-1], (n - 1 - arg)[::-1]


def _transition(D, back, fwd=FWD):
    idx = np.arange(len(D))
    best, arg = D.copy(), idx.copy()
    for cost, carg in (
        (lambda v, a: (v + DEL * idx, a))(*_prefix_min_excl(D - DEL * idx)),
        (lambda v, a: (v + fwd, a))(*_prefix_min_excl(D)),
        (lambda v, a: (v + back, a))(*_suffix_min_excl(D)),
    ):
        m = cost < best
        best[m], arg[m] = cost[m], carg[m]
    return best, arg


def sub_costs(asr_norm, script_norm):
    S = cdist(asr_norm, script_norm, scorer=fuzz.ratio, workers=-1, dtype=np.float32)
    return np.clip((90.0 - S) / 40.0, 0.0, 1.0)


def align(asr_words, script_words, back_costs, fwd_costs=None, start_cost=START):
    """asr_words: [{text,...}]; script_words: [{w,...}]; back_costs[k]: cost of a backward
    jump on the transition into ASR word k. Returns per-ASR-word records."""
    M, N = len(asr_words), len(script_words)
    if M == 0:
        return []
    a = [norm_word(w["text"]) or "_" for w in asr_words]
    s = [w["w"] for w in script_words]
    C = sub_costs(a, s)
    D = np.full(N + 1, start_cost, dtype=np.float64)
    D[0] = 0.0
    bp_prev = np.zeros((M, N + 1), dtype=np.int32)
    bp_match = np.zeros((M, N + 1), dtype=bool)
    for k in range(M):
        T, Targ = _transition(D, back_costs[k], FWD if fwd_costs is None else fwd_costs[k])
        Dm = np.full(N + 1, np.inf)
        Dm[1:] = T[:-1] + C[k]
        Di = T + INS
        use_m = Dm < Di
        D = np.where(use_m, Dm, Di)
        bp_match[k] = use_m
        bp_prev[k] = np.where(use_m, np.r_[0, Targ[:-1]], Targ)
    j = int(np.argmin(D))
    out = [None] * M
    for k in range(M - 1, -1, -1):
        m = bool(bp_match[k, j])
        tpos = j - 1 if m else j          # position just before this word
        prev = int(bp_prev[k, j])
        out[k] = {"k": k, "idx": (j - 1) if m else None,
                  "cost": float(C[k, j - 1]) if m else INS,
                  "jump": "back" if prev > tpos else ("skip" if prev < tpos else None),
                  "from": prev, "to": tpos}
        j = prev
    return out


# ---------------------------------------------------------------------------
# Takes ("runs") and resolution

def build_runs(asr_words, path, boundaries, head=0.35):
    """Split the aligned ASR stream into runs (takes) and give each run the span of
    source audio it may use: [t_lo, t_hi] within its session.

    boundaries: {k: event} -- an event sits just before ASR word k. Events:
      {"kind": "clap", "t", "t0", "t1", "strength"} | {"kind": "marker", "t"} | {"kind": "session"}
    A marker or a session change always splits; so does any backward jump. A strong clap
    splits only when it's certain or a re-read follows it (within 3 words) -- otherwise
    it was something else (a click, a bump) and the reading simply carries on.
    """
    boundaries = dict(boundaries)
    for k, b in list(boundaries.items()):
        if b["kind"] == "clap" and b.get("strength") == "strong" and not b.get("certain"):
            nxt = [rec for rec in path if k <= rec["k"] < k + 3]
            if not any(rec["jump"] == "back" for rec in nxt):
                boundaries[k] = dict(b, strength="weak", demoted=True)
    runs, cur = [], None
    for rec, w in zip(path, asr_words):
        k = rec["k"]
        b = boundaries.get(k)
        hard = b is not None and (b["kind"] != "clap" or b.get("strength") == "strong")
        if cur is None or rec["jump"] == "back" or hard:
            # a restart that coincides with any clap (even a weak one) is a clapped retake
            clap_ev = b if (b is not None and b["kind"] in ("clap", "marker")) else None
            opened = "session" if cur is None else (b["kind"] if hard else ("clap" if clap_ev else "restart"))
            cur = {"id": len(runs), "start_k": k, "session": w["session"],
                   "opened_by": opened, "event": b if (hard or clap_ev) else None, "words": []}
            runs.append(cur)
        cur["words"].append({"k": k, "idx": rec["idx"], "cost": rec["cost"],
                             "t0": w["t0"], "t1": w["t1"], "text": w["text"]})
    for r in runs:
        al = [x for x in r["words"] if x["idx"] is not None]
        r["good"] = sum(1 for x in al if x["cost"] <= GOOD)
        r["lo"] = min((x["idx"] for x in al), default=None)
        r["hi"] = max((x["idx"] for x in al), default=None)
        r["anchored"] = r["good"] >= 3 and r["lo"] is not None and r["hi"] - r["lo"] >= 2
    return runs


def run_extents(runs, session_bounds, head=0.35):
    """Assign each run the audio it may use, so no source audio is used twice and
    claps / flubs between takes are excluded."""
    for i, r in enumerate(runs):
        s0, s1 = session_bounds[r["session"]]
        r["t_lo"], r["t_hi"] = s0, s1
    for prev, r in zip(runs, runs[1:]):
        if prev["session"] != r["session"]:
            continue
        ev = r["event"]
        if r["opened_by"] == "clap":
            cut_hi, cut_lo = ev["t0"], ev["t1"]          # excise the clap itself
        elif r["opened_by"] == "marker":
            cut_hi = cut_lo = ev["t"]
        else:  # unclapped restart: split in the gap, giving the new take its breath
            pl, nf = prev["words"][-1]["t1"], r["words"][0]["t0"]
            cut_hi = cut_lo = max(pl + 0.02, nf - head)
        prev["t_hi"] = min(prev["t_hi"], cut_hi)
        r["t_lo"] = max(r["t_lo"], cut_lo)
    return runs


def piece_times(runs, pieces, n_script, head=0.35, tail_cap=6.0, first_head=1.0, outro_cap=240.0):
    """Turn script-range pieces into source-audio time ranges inside their run's extent."""
    out = []
    for n, p in enumerate(pieces):
        r = runs[p["run"]]
        ws = r["words"]
        inside = [i for i, x in enumerate(ws) if x["idx"] is not None and p["lo"] <= x["idx"] <= p["hi"]]
        if not inside:
            continue
        fi, li = inside[0], inside[-1]
        first, last = ws[fi], ws[li]
        lo = r["t_lo"] if fi == 0 else max(r["t_lo"], ws[fi - 1]["t1"] + 0.05)
        t0 = max(lo, first["t0"] - (first_head if n == 0 else head))
        covers_end = p["hi"] >= n_script - 1
        if covers_end and n == len(pieces) - 1:
            # outro (e.g. "soft breathing ... fade out"): keep everything to the end of the take
            t1 = min(r["t_hi"], last["t1"] + outro_cap)
        else:
            t1 = min(r["t_hi"], last["t1"] + tail_cap)
            if li + 1 < len(ws):
                t1 = min(t1, ws[li + 1]["t0"] - 0.08)
        out.append(dict(p, session=r["session"], t0=t0, t1=max(t1, last["t1"]),
                        w_first=first["t0"], w_last=last["t1"]))
    return out


def resolve(runs, n_script, overrides=None):
    """owner[j] = id of the last anchored run (in recording order) covering script word j.
    overrides: {(lo, hi): run_id} forced choices from the review UI."""
    owner = np.full(n_script, -1, dtype=np.int32)
    for r in runs:
        if r["anchored"]:
            owner[r["lo"]: r["hi"] + 1] = r["id"]
    for (lo, hi), rid in (overrides or {}).items():
        r = runs[rid]
        if r["lo"] is None:
            continue
        a, b = max(lo, r["lo"]), min(hi, r["hi"])
        if a <= b:
            owner[a: b + 1] = rid
    pieces, j = [], 0
    while j < n_script:
        o, a = int(owner[j]), j
        while j < n_script and owner[j] == o:
            j += 1
        if o >= 0:
            pieces.append({"run": o, "lo": a, "hi": j - 1})
    return owner, pieces
