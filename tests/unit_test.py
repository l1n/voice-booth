"""Small unit checks that need no recordings. Run: result/bin/python3 -I tests/unit_test.py"""
import os, sys
import numpy as np
sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src"))
from booth.process import extend_unheard_starts

SR = 48000
rng = np.random.default_rng(1)


def session(bursts, dur=20.0):
    """Room noise at -84 dBFS with hushed bursts (-45 dBFS) at the given (t0, t1)."""
    x = (rng.standard_normal(int(dur * SR)) * 10 ** (-84 / 20)).astype(np.float32)
    for a, b in bursts:
        n = int((b - a) * SR)
        x[int(a * SR): int(a * SR) + n] += (rng.standard_normal(n) * 10 ** (-45 / 20)).astype(np.float32)
    return x


def floor(x):
    return float(np.percentile(10 * np.log10((x[: len(x) // 2400 * 2400].reshape(-1, 2400) ** 2).mean(1) + 1e-12), 10))


def run(bursts, piece, runs, prev=None):
    x = session(bursts)
    pieces = ([prev] if prev else []) + [piece]
    out = extend_unheard_starts([dict(p) for p in pieces], runs, [(x, SR)], {0: floor(x)}, log=lambda *a: None)
    return out[-1]["t0"]


opening = [(4.7, 5.2), (5.5, 5.9), (6.55, 7.3)]
runs = [{"t_lo": 3.1}, {"t_lo": 3.1}]
piece = {"run": 0, "lo": 9, "hi": 50, "session": 0, "t0": 7.56, "t1": 19.0, "w_first": 8.56}
checks = {
    "hushed opening before the first recognized word is kept": abs(run(opening + [(8.2, 9.0)], piece, runs) - 4.4) < 0.1,
    "never earlier than where the take began (room tone / clap)": run(opening, piece, [{"t_lo": 5.4}]) >= 5.4,
    "left alone when an earlier take covers the words before it":
        run(opening, dict(piece, lo=9, run=1), runs,
            prev={"run": 0, "lo": 0, "hi": 8, "session": 0, "t0": 0.5, "t1": 2.0, "w_first": 1.0}) == 7.56,
    "stops at a long silence (older noise isn't the line's start)":
        abs(run([(0.5, 1.0)] + opening[2:], piece, runs) - 6.25) < 0.1,
    "at most ~0.7 s per missing word": run(opening, dict(piece, lo=1), runs) >= 8.56 - 1.0 - 0.7 - 0.31,
}
# headphone placement of SFX
from booth.render import sfx_angle, spatialize
angles = [sfx_angle({"role": "sheets", "kind": "oneshot", "use": k}) for k in range(5)]
tone = (rng.standard_normal(SR) * 0.1).astype(np.float32)      # noise: an unambiguous delay
st = spatialize(tone, -40)
lvl = lambda a: 10 * np.log10((a ** 2).mean())
lag = int(np.argmax(np.correlate(st[2000:6000, 1], st[2000:4000, 0], "valid")))
checks.update({
    "each reuse of a sound moves to the other side": all(np.sign(a) != np.sign(b) for a, b in zip(angles[1:], angles[2:]))
        and len(set(angles)) >= 4,
    "beds stay nearer the middle": abs(sfx_angle({"role": "rain", "kind": "loop", "use": 1})) < 30,
    "an angle in sfx.json overrides": sfx_angle({"role": "sheets", "angle": 70, "use": 3}) == 70,
    "left of centre is louder (and earlier) on the left": lvl(st[:, 0]) - lvl(st[:, 1]) > 3 and 0 < lag <= 40,
    "centre stays the plain mono signal": np.array_equal(spatialize(tone, 0)[:, 0], tone),
})
for k, ok in checks.items():
    print(("  ok   " if ok else "  FAIL ") + k)
print(f"{sum(checks.values())}/{len(checks)} pass")
sys.exit(0 if all(checks.values()) else 1)
