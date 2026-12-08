"""Effects the review editor can put on a stretch of the voice (edits.json "fx" ops).

Each is applied to the cleaned voice track in master time, with short crossfades at the
edges; echo/reverb tails ring on past the selection over what follows.
"""
import os, subprocess, tempfile
import numpy as np
import soundfile as sf

from .asr import BIN

SR = 48000
FFMPEG = os.path.join(BIN, "ffmpeg")
_P = 1.12246  # two semitones

# name: (menu label, spec)
FX = {
    "echo":       ("Echo",                       {"af": "aecho=0.85:0.7:230|460:0.32|0.16", "tail": 1.2}),
    "room":       ("Reverb — room",              {"ir": (0.45, 0.22), "tail": 0.8}),
    "hall":       ("Reverb — big space",         {"ir": (1.8, 0.32), "tail": 2.5}),
    "distant":    ("Distant (across the room)",  {"af": "lowpass=f=3800,volume=0.55", "ir": (0.8, 0.5), "tail": 1.2}),
    "muffled":    ("Muffled (behind a door)",    {"af": "lowpass=f=650,lowpass=f=900,volume=0.75"}),
    "phone":      ("Telephone",                  {"af": "highpass=f=330,highpass=f=330,lowpass=f=3300,lowpass=f=3300,"
                                                         "acrusher=bits=9:mix=0.2,volume=1.6"}),
    "close":      ("Close & warm",               {"af": "equalizer=f=160:t=q:w=1:g=3,equalizer=f=4500:t=q:w=1.5:g=-2"}),
    "pitch_up":   ("Pitch up",                   {"af": f"asetrate={SR * _P:.0f},aresample={SR},atempo={1 / _P:.5f}"}),
    "pitch_down": ("Pitch down",                 {"af": f"asetrate={SR / _P:.0f},aresample={SR},atempo={_P:.5f}"}),
    "louder":     ("Louder (+4 dB)",             {"gain": 4.0}),
    "quieter":    ("Quieter (−4 dB)",            {"gain": -4.0}),
    "mute":       ("Silence (keep the time)",    {"gain": -120.0}),
    "fade_in":    ("Fade in",                    {"fade": "in"}),
    "fade_out":   ("Fade out",                   {"fade": "out"}),
}


def labels():
    return {k: v[0] for k, v in FX.items()}


def _ffmpeg_af(x, af):
    with tempfile.TemporaryDirectory() as td:
        a, b = os.path.join(td, "a.wav"), os.path.join(td, "b.wav")
        sf.write(a, x, SR, subtype="FLOAT")
        r = subprocess.run([FFMPEG, "-hide_banner", "-loglevel", "error", "-y", "-i", a, "-af", af,
                            "-ar", str(SR), "-ac", "1", "-c:a", "pcm_f32le", b], capture_output=True, text=True)
        if r.returncode != 0:
            raise RuntimeError("effect failed: " + r.stderr[-500:])
        y, _ = sf.read(b, dtype="float32")
    return y


def _reverb_ir(rt60, seed=3):
    rng = np.random.default_rng(seed)
    n = int(rt60 * SR)
    t = np.arange(n) / SR
    ir = rng.standard_normal(n).astype(np.float32) * np.exp(-6.9 * t / rt60)
    # darker as it decays: one-pole lowpass whose cutoff falls over time (cheap approximation)
    y, a = 0.0, 0.0
    out = np.empty_like(ir)
    for i in range(n):
        a = 0.55 - 0.4 * (i / n)
        y += a * (ir[i] - y)
        out[i] = y
    out[: int(0.012 * SR)] = 0.0                         # pre-delay
    return out / (np.sqrt((out ** 2).sum()) + 1e-9)


def process(seg, name):
    """seg (dry) -> (wet of same length, tail after it)."""
    spec = FX[name][1]
    tail = int(spec.get("tail", 0.0) * SR)
    x = np.concatenate([seg, np.zeros(tail, np.float32)])
    if "gain" in spec:
        return seg * (10 ** (spec["gain"] / 20)), np.zeros(0, np.float32)
    if "fade" in spec:
        r = np.linspace(0, 1, len(seg), dtype=np.float32) ** 2
        return seg * (r if spec["fade"] == "in" else r[::-1]), np.zeros(0, np.float32)
    y = x
    if "af" in spec:
        y = _ffmpeg_af(x, spec["af"])
        y = np.pad(y, (0, max(0, len(x) - len(y))))[: len(x)]
    if "ir" in spec:
        from scipy.signal import oaconvolve
        rt, wet = spec["ir"]
        y = y + wet * oaconvolve(y, _reverb_ir(rt))[: len(y)].astype(np.float32) * 3.0
    return y[: len(seg)].astype(np.float32), y[len(seg):].astype(np.float32)


def apply(v, ranges, log=None, xf=0.012):
    """ranges: [(o0, o1, fx name)] in master seconds. Returns the processed track (may be longer
    if a tail rings past the end)."""
    v = v.copy()
    nx = int(xf * SR)
    for o0, o1, name in sorted(ranges):
        if name not in FX:
            continue
        a, b = max(0, int(o0 * SR)), min(len(v), int(o1 * SR))
        if b - a < 2 * nx:
            continue
        wet, tail = process(v[a:b], name)
        ramp = np.linspace(0, 1, nx, dtype=np.float32)
        mix = wet.copy()
        mix[:nx] = v[a:a + nx] * (1 - ramp) + wet[:nx] * ramp
        mix[-nx:] = wet[-nx:] * (1 - ramp) + v[b - nx:b] * ramp
        v[a:b] = mix
        if len(tail):
            need = b + len(tail)
            if need > len(v):
                v = np.pad(v, (0, need - len(v)))
            v[b:need] += tail
        if log:
            log(f"effect {FX[name][0].lower()}: {o0:.2f}-{o1:.2f} s")
    return v


def src_to_out(analysis, session, t0, t1):
    """Master-time ranges covering source [t0, t1] of a session (via the EDL)."""
    out = []
    for e in analysis["edl"]:
        if e.get("roomtone") or e["session"] != session:
            continue
        a, b = max(t0, e["src_t0"]), min(t1, e["src_t1"])
        if b > a:
            out.append((e["out_t0"] + a - e["src_t0"], e["out_t0"] + b - e["src_t0"]))
    return out
