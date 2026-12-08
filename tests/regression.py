"""Acceptance checks on the synthetic two-session project (run: booth's python -I tests/regression.py)."""
import json, os, sys
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))
sys.path.insert(0, os.path.dirname(__file__))
from rapidfuzz import fuzz
from booth import asr, claps, process, render
from booth.process import attach_sources
import make_synth as m

P = sys.argv[1]
a = process.analyze(P, model="base.en", log=lambda *_: None)
v, _ = render.assemble_voice(P, a)
got = " ".join(w["text"] for w in asr.transcribe(v, 48000, model="base.en")).lower()
exp = " ".join([m.L1, m.L2, m.L3, m.L4, m.L5]).lower()
sp = os.path.join(P, "build", "sfx.json")       # from `booth sfx` (needs a Freesound token); optional
srcs = json.load(open(sp))["sources"] if os.path.exists(sp) else {}
out = render.build_final(P, a, attach_sources(a["sfx_plan"], srcs), out_name="master", fmt="mp3")
meas = render.measure(out)
first_word = next(t for t in a["word_times"] if t)[0]
checks = {
    "flub removed": "blorp" not in got,
    "restart fragment removed": got.count("weather") == 1,
    "deliberate repeat kept": got.count("sleep") == 2,
    "last/pickup take wins": a["pieces"][0]["session"] == 1,
    "no strong claps remain": not any(c["strength"] == "strong" for c in claps.detect(v, 48000)),
    "clicks aren't retakes (2 real claps used)": [s.get("claps_used") for s in a["sessions"]] == [2, 0],
    "breathing outro kept": a["duration"] - max(t[1] for t in a["word_times"] if t) > 8,
    "transcript match >= 97%": fuzz.ratio(got, exp) >= 97,
    "door SFX leads the first line": a["sfx_plan"][0]["at"] < 1.0 and first_word > 3.5,
    "master at -16 LUFS (+-0.3)": abs(meas["I"] + 16) <= 0.3,
    "true peak <= -1.5 dBTP": meas["TP"] <= -1.45,
}
for k, ok in checks.items():
    print(("  ok   " if ok else "  FAIL ") + k)
print(f"{sum(checks.values())}/{len(checks)} pass   (master {meas['I']} LUFS / {meas['TP']} dBTP)")
sys.exit(0 if all(checks.values()) else 1)
