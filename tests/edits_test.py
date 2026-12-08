"""Editor features on the synthetic project: a cut, an effect, the mic profile + outro.
Run after tests/regression.py has built projects/_synth. Makes its own reference "release"
(macOS `say`, EQ'd brighter, ending in a sign-off) as the hidden profile `_test`."""
import json, os, subprocess, sys
import numpy as np
import soundfile as sf

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "src"))
from booth import asr, profile, render
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from make_synth import tts, SR

proj = sys.argv[1]
name = os.path.basename(proj.rstrip("/"))
for f in ("edits.json",):
    if os.path.exists(os.path.join(proj, f)):
        os.remove(os.path.join(proj, f))
# pick the words to edit from a transcript built the same way the edited render will be
r = subprocess.run([os.path.join(ROOT, "booth"), "build", name], capture_output=True, text=True)
assert r.returncode == 0, r.stderr[-2000:]
tr = json.load(open(os.path.join(proj, "build", "transcript.json")))
W = tr["words"]
def find(*texts):
    toks = [w["text"].lower().strip(".,!?") for w in W]
    for i in range(len(W) - len(texts) + 1):
        if all(toks[i + k] == t for k, t in enumerate(texts)):
            return W[i: i + len(texts)]
    raise SystemExit(f"words not found: {texts}")
cut = find("absolutely", "lovely")
echo = find("one", "more", "story")
before = json.load(open(os.path.join(proj, "build", "analysis.json")))["duration"]
ops = [{"id": "c1", "op": "cut", "sid": cut[0]["sid"], "t0": cut[0]["s0"] - 0.05, "t1": cut[-1]["s1"] + 0.05},
       {"id": "f1", "op": "fx", "sid": echo[0]["sid"], "t0": echo[0]["s0"], "t1": echo[-1]["s1"], "fx": "echo"}]
json.dump({"version": 1, "ops": ops}, open(os.path.join(proj, "edits.json"), "w"))
meta_p = os.path.join(proj, "project.json")
meta = json.load(open(meta_p)) if os.path.exists(meta_p) else {}
# a reference release: other lines in the same voice, brighter and thinner, then a sign-off
import tempfile
lines = ["Hello again, it's nice to have you back for another evening.",
         "I've been looking forward to this all week, honestly.",
         "Let's get comfortable, the night is long and there's no hurry at all.",
         "Tell me about your day. Was it a good one, or a hard one?",
         "Either way, you're here now, and that's what matters."]
gap = np.zeros(int(0.6 * SR), np.float32)
rel = np.concatenate(sum([[tts(t), gap] for t in lines * 2], []) + [gap, tts("You've been listening to the test booth. Come again soon."), gap, gap])
rel = rel + np.float32(10 ** (-72 / 20)) * np.random.default_rng(3).standard_normal(len(rel)).astype(np.float32)
with tempfile.TemporaryDirectory() as td:
    raw_p, rel_p = os.path.join(td, "raw.wav"), os.path.join(td, "release.wav")
    sf.write(raw_p, rel, SR)
    subprocess.run([os.path.join(asr.BIN, "ffmpeg"), "-loglevel", "error", "-y", "-i", raw_p, "-af",
                    "highpass=f=120,equalizer=f=300:t=o:w=1.5:g=-7,equalizer=f=2500:t=o:w=1.5:g=7", rel_p], check=True)
    profile.make("_test", rel_p, outro="auto", log=lambda *_: None)
json.dump(dict(meta, profile="_test"), open(meta_p, "w"))
r = subprocess.run([os.path.join(ROOT, "booth"), "all", name], capture_output=True, text=True)
assert r.returncode == 0, r.stderr[-2000:]

a = json.load(open(os.path.join(proj, "build", "analysis.json")))
tr = json.load(open(os.path.join(proj, "build", "transcript.json")))
info = json.load(open(os.path.join(proj, "build", "render.json")))
cut_words = [w["text"].lower().strip(".,") for w in tr["words"] if w["cut"]]
master = os.path.join(proj, "build", "master.mp3")
m = render.measure(master)
y = profile._decode(master)
heard = " ".join(w["text"] for w in asr.transcribe(y, 48000, model="small.en")).lower()
prof = profile.load("_test")
tgt = np.array([np.nan if v is None else v for v in prof["voice_db"]])
band = (profile.BANDS >= 150) & (profile.BANDS <= 6000)
raw, _ = sf.read(os.path.join(proj, "build", "voice_raw.wav"), dtype="float32")
err_raw = np.sqrt(np.nanmean((profile.ltas(raw) - tgt)[band] ** 2))
err_master = np.sqrt(np.nanmean((profile.ltas(y[: int(a["duration"] * 48000)]) - tgt)[band] ** 2))
checks = {
    "cut words flagged in transcript": cut_words == ["absolutely", "lovely"],
    "cut shortens the timeline": before - a["duration"] > 0.5,
    "cut words gone from the master": "absolutely lovely" not in heard and "the weather today was" in heard
                                      and "kind of afternoon" in heard,
    "echo applied where asked": any(n == "echo" for _, _, n in info["effects"]),
    # whisper is unreliable on the very last (hushed) words of a file, so: the sign-off starts
    # where it should, and its speech level matches the voice
    "outro overdubbed at the end, level-matched": bool(info["outro"]) and "been listening to the test" in heard[-120:]
        and abs(render._active_level(y[int(info["outro"]["at"] * 48000): int((info["outro"]["at"] + info["outro"]["dur"]) * 48000)]) - render._active_level(y[int(5 * 48000): int(info["outro"]["at"] * 48000)])) < 3,
    "voice moved toward the profile EQ": err_master < err_raw - 1.0,
    "master still at -16 LUFS / <= -1.5 dBTP": abs(m["I"] + 16) <= 0.3 and m["TP"] <= -1.45,
}
for k, ok in checks.items():
    print(("  ok   " if ok else "  FAIL ") + k)
print(f"{sum(checks.values())}/{len(checks)} pass   (EQ error {err_raw:.1f} -> {err_master:.1f} dB; "
      f"timeline {before:.1f} -> {a['duration']:.1f} s; outro at {info['outro'] and info['outro']['at']} s)")
print("heard tail:", heard[-140:])
