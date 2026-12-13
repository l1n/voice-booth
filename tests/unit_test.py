"""Small unit checks that need no recordings. Run: result/bin/python3 -I tests/unit_test.py"""
import os, sys
import numpy as np
sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src"))
os.environ["BOOTH_SFXROLES"] = "/nonexistent/sfxroles.json"     # built-in sound roles only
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
# script cue formats: marked ("SFX: ...") and plain stage directions
from booth import script
from booth.process import plan_sfx
from booth.render import sfx_preview


def plan_of(text):
    items = script.parse(text)
    words = script.script_words(items)
    wt = [[1.0 + 0.4 * j, 1.3 + 0.4 * j] for j in range(len(words))]
    return items, plan_sfx(items, words, wt, 1.0 + 0.4 * len(words))


plain = """Hi there, how are you doing today?

[Speaker pours a glass of water]

<...>

[She sits down, rain sfx]

You okay? You seem a little bit quiet tonight.

[Listener's phone starts buzzing]

Ignore it, it can wait until the morning.

[Rain sfx pause]

Okay. Good night then, sleep well.

[Moving slowly; rubbing sfx]

Mm. That's nice."""
items, plan = plan_of(plain)
by = {it["raw"]: it for it in items}
roles = [(pl["role"], pl.get("until")) for pl in plan]
rain = next(pl for pl in plan if pl["role"] == "rain")
phone = next(pl for pl in plan if pl["role"] == "phone")
stop_at = next(pl["at"] for pl in plan if pl["role"] == "rub")
marked_items, marked_plan = plan_of("Hello there.\n\n[sighs, SFX: door opens]\n\n[her phone is buzzing]\n\nBye now.")
checks.update({
    "<...> is a listener gap": by["<...>"]["kind"] == "gap",
    "a bracket that says 'sfx' is a cue": by["[She sits down, rain sfx]"]["cues"] == ["rain sfx"]
        and by["[She sits down, rain sfx]"]["scene"] == "She sits down",
    "a plain bracket naming a sound is a cue": [r for r, _ in roles[:3]] == ["pour", "rain", "phone"],
    # the pause sits a 6-word line (2.4 s) before the next cue: the bed ends there, not at the cue
    "'sfx pause' stops the bed": rain["until"] is not None and rain["until"] <= stop_at - 2.0,
    "an incidental sound plays over a bed instead of ending it": rain["until"] > phone["at"] + 1,
    "tempo comes from the whole bracket": next(pl for pl in plan if pl["role"] == "rub")["rate"] == 0.85,
    "with SFX: markers, only marked sounds count": [pl["role"] for pl in marked_plan] == ["door_steps"]
        and next(it for it in marked_items if "phone" in it["raw"])["cues"] == [],
    "no sounds: the preview is skipped, not a crash": sfx_preview("/nonexistent", []) is None,
})
for k, ok in checks.items():
    print(("  ok   " if ok else "  FAIL ") + k)
print(f"{sum(checks.values())}/{len(checks)} pass")
sys.exit(0 if all(checks.values()) else 1)
