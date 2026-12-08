"""Build a synthetic project with two recorded sessions exercising the retake logic."""
import json, os, subprocess, sys, tempfile
import numpy as np
import soundfile as sf

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))
from booth.claps import synth_clap
from booth.asr import BIN

SR = 48000
rng = np.random.default_rng(1)


def tts(text, voice=None):
    with tempfile.TemporaryDirectory() as td:
        a, w = os.path.join(td, "a.aiff"), os.path.join(td, "a.wav")
        subprocess.run(["say"] + (["-v", voice] if voice else []) + ["-o", a, text], check=True)
        subprocess.run([os.path.join(BIN, "ffmpeg"), "-loglevel", "error", "-y", "-i", a,
                        "-ar", str(SR), "-ac", "1", w], check=True)
        x, _ = sf.read(w, dtype="float32")
    return 0.125 * x / (np.abs(x).max() + 1e-9)       # speech peaks ~ -18 dBFS, like a real mic


def click(amp=0.25):
    """A mouse/tongue click: a ~1 ms treble tick, louder than the speech peaks but no body."""
    from scipy.signal import butter, sosfilt
    n = int(0.004 * SR)
    t = np.arange(n) / SR
    s = sosfilt(butter(4, 4000, "highpass", fs=SR, output="sos"), rng.standard_normal(n)) * np.exp(-t / 0.0006)
    return (amp * s / np.abs(s).max()).astype(np.float32)


def with_click(x, at=0.45):
    x = x.copy()
    c = click()
    i = int(len(x) * at)
    x[i:i + len(c)] += c
    return x


def sil(s):
    return np.zeros(int(s * SR), np.float32)


def breath(dur=2.2):
    n = int(dur * SR)
    from scipy.signal import butter, sosfilt
    noise = sosfilt(butter(2, [300, 2500], "bandpass", fs=SR, output="sos"), rng.standard_normal(n))
    env = np.sin(np.linspace(0, np.pi, n)) ** 2
    return (0.06 * noise * env / np.abs(noise).max()).astype(np.float32)


def write_session(proj, sid, parts, roomtone=None, markers=()):
    x = np.concatenate(parts)
    x = x + (10 ** (-62 / 20)) * rng.standard_normal(len(x)).astype(np.float32)  # room noise
    d = os.path.join(proj, "sessions", sid)
    os.makedirs(d, exist_ok=True)
    sf.write(os.path.join(d, "audio.flac"), x, SR, subtype="PCM_24")
    json.dump({"sr": SR, "roomtone": roomtone, "markers": list(markers)},
              open(os.path.join(d, "session.json"), "w"))
    return len(x) / SR


L1 = "Hey there, sorry I'm so late tonight. The train was stuck outside the station for an hour."
L2 = "I know, I know. I should have called you the moment it stopped moving."
L3 = "The weather today was absolutely lovely, the kind of afternoon where everyone in the park looks happy."
L4 = "Go back to sleep. Go back to sleep. I'll tell you everything in the morning, I promise."
L5 = "Okay, one more story, and then it really is time for bed."

if __name__ == "__main__":
    proj = sys.argv[1]
    os.makedirs(proj, exist_ok=True)
    import shutil
    shutil.copy(os.path.join(os.path.dirname(__file__), "test_script.md"), os.path.join(proj, "script.md"))
    clap = synth_clap(SR, amp=0.8)
    s1 = [sil(2.0), sil(0.8), tts(L1), sil(1.5),
          tts("I know, I know. I should have called you the moment it stopped. Uh, blorp, what"),
          sil(0.6), clap, sil(0.9), tts(L2), sil(1.5),
          tts("The weather today was absolutely"), sil(0.5), with_click(tts(L3)), sil(1.2),
          tts(L4), sil(6.0), tts(L5), sil(1.0), clap, sil(0.7)]
    s1 += [b for _ in range(4) for b in (breath(), sil(1.0))]
    d1 = write_session(proj, "20261207-120000", s1, roomtone=[0.0, 2.0])
    d2 = write_session(proj, "20261207-130000", [sil(1.0), tts(L1, "Samantha"), sil(1.0)])
    print(f"session 1: {d1:.1f}s, session 2: {d2:.1f}s")
