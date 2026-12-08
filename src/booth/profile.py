"""Mic profiles: the sound of a finished release, to match new recordings to it.

A profile holds the long-term spectrum of the voice in a reference release (speech
frames only, 1/6-octave bands, normalized to 0 dB over 300-3000 Hz), its loudness,
and optionally the performer's outro clip lifted from it. At render time the new
voice is measured the same way and a gentle linear-phase EQ moves it onto the
reference curve; the master goes to the reference loudness; the outro is overdubbed.

    booth profile make myvoice <audio file | soundgasm.net post URL> --outro auto
    booth profile use <project> myvoice
"""
import json, os, re, subprocess, urllib.request
import numpy as np
import soundfile as sf

from .asr import BIN, ROOT
from .paths import PROFILES

SR = 48000
BANDS = np.geomspace(40.0, 16000.0, int(round(6 * np.log2(16000 / 40))) + 1)
MAX_DB = 8.0


def path(name):
    return os.path.join(PROFILES, f"{name}.json")


def load(name):
    if not name:
        return None
    p = path(name)
    return json.load(open(p)) if os.path.exists(p) else None


def list_profiles():
    if not os.path.isdir(PROFILES):
        return []
    return sorted(f[:-5] for f in os.listdir(PROFILES) if f.endswith(".json") and not f.startswith("_"))


# ---------------------------------------------------------------------------
# measuring

def ltas(x, sr=SR, chunk_s=30.0):
    """Long-term average spectrum of the *speech* in x, as dB per band (normalized)."""
    f, S = speech_psd(x, sr, chunk_s)
    out = []
    for fc in BANDS:
        m = (f >= fc / 2 ** (1 / 12)) & (f < fc * 2 ** (1 / 12))
        out.append(10 * np.log10(S[m].mean() + 1e-20) if m.any() else np.nan)
    out = np.array(out)
    mid = (BANDS >= 300) & (BANDS <= 3000)
    return out - np.nanmean(out[mid])


def speech_psd(x, sr=SR, chunk_s=30.0):
    """Average power spectrum (f, S) over the speech frames of x (4096-point, ~12 Hz bins at 48 kHz)."""
    from scipy.signal import stft
    x = np.asarray(x, np.float32)
    nper = 4096
    acc_p, acc_n = None, 0
    # frame energies first, to pick speech frames (louder half of the frames above noise)
    hop = nper // 2
    n = (len(x) - nper) // hop
    if n < 20:
        raise ValueError("too little audio to measure")
    e = np.array([float((x[i * hop: i * hop + nper] ** 2).mean()) for i in range(0, n)])
    edb = 10 * np.log10(e + 1e-20)
    floor = np.percentile(edb, 10)
    thr = max(floor + 20, np.percentile(edb, 50))
    step = int(chunk_s * sr) // hop * hop
    for s0 in range(0, len(x), step):
        seg = x[s0: s0 + step + nper]
        if len(seg) < nper * 2:
            continue
        f, _, Z = stft(seg, sr, nperseg=nper, noverlap=nper - hop, window="hann", padded=False, boundary=None)
        P = np.abs(Z) ** 2
        k0 = s0 // hop
        keep = (edb[k0: k0 + P.shape[1]] > thr) if k0 + P.shape[1] <= len(edb) else \
            np.concatenate([edb[k0:] > thr, np.zeros(k0 + P.shape[1] - len(edb), bool)])
        if keep.any():
            s = P[:, keep].sum(1)
            acc_p = s if acc_p is None else acc_p + s
            acc_n += int(keep.sum())
    return f, acc_p / max(1, acc_n)


# ---------------------------------------------------------------------------
# mic and voice measures (beyond the EQ curve)

def _frame_levels(x, sr=SR, hop_s=0.05):
    hop = int(hop_s * sr)
    n = len(x) // hop
    return 10 * np.log10((np.asarray(x[: n * hop], np.float64).reshape(n, hop) ** 2).mean(1) + 1e-20)


def noise_stats(x, sr=SR):
    """Noise floor (dBFS, quietest 10% of 50 ms frames), speech level, and their difference.
    A floor below -85 dBFS means the release was gated to digital silence between phrases."""
    db = _frame_levels(x, sr)
    floor = float(np.percentile(db, 10))
    speech = db[db > max(floor + 15, np.percentile(db, 50))]
    sp = float(np.median(speech)) if len(speech) else float(np.median(db))
    return {"noise_floor_dbfs": round(floor, 1), "speech_dbfs": round(sp, 1), "snr_db": round(sp - floor, 1),
            "gated": floor < -85}


def low_end(f, S, f0_lo, f0_med):
    """How much sits below the voice: power 25 Hz .. 0.75*f0_lo relative to the f0 band
    (0.8*f0_lo .. 2*f0_med), in dB. Mic, distance (proximity effect), rumble and high-pass
    filters all move this; the voice itself has almost nothing down there."""
    sub = (f >= 25) & (f <= 0.75 * f0_lo)
    band = (f >= 0.8 * f0_lo) & (f <= 2 * f0_med)
    if sub.sum() < 2 or band.sum() < 2:
        return None
    return float(10 * np.log10(S[sub].mean() / S[band].mean()))


def hf_extension(f, S):
    """Highest frequency where the speech spectrum is within 30 dB of its 1-3 kHz level."""
    ref = 10 * np.log10(S[(f >= 1000) & (f <= 3000)].mean() + 1e-20)
    above = np.where((f > 3000) & (10 * np.log10(S + 1e-20) > ref - 30))[0]
    return float(f[above[-1]]) if len(above) else 3000.0


def _hp_gain2(f, fc, poles=2):
    """|H|^2 of a Butterworth high-pass (poles = order)."""
    return 1.0 / (1.0 + (fc / np.maximum(f, 1e-3)) ** (2 * poles))


def match_highpass(f, S, f0_lo, f0_med, target_db, poles=2):
    """High-pass corner that brings low_end(S) down to target_db, never above 0.8*f0_lo (so the
    fundamental stays whole) and never below 30 Hz. Returns (corner Hz, low_end after)."""
    hi = max(40.0, 0.8 * f0_lo)
    best = (30.0, low_end(f, S * _hp_gain2(f, 30.0, poles), f0_lo, f0_med))
    for fc in np.geomspace(30.0, hi, 60):
        le = low_end(f, S * _hp_gain2(f, fc, poles), f0_lo, f0_med)
        if le is None:
            continue
        best = (float(fc), le)
        if le <= target_db:
            break
    return round(best[0], 1), round(best[1], 1)


def _speech_chunks(x, sr, max_seconds):
    """Up to max_seconds of the speech in x, as evenly spread 2-6 s stretches (for Praat)."""
    db = _frame_levels(x, sr)
    floor = np.percentile(db, 10)
    on = db > max(floor + 15, np.percentile(db, 45))
    segs, i = [], 0
    while i < len(on):
        if on[i]:
            j = i
            while j < len(on) and on[j]:
                j += 1
            if j - i >= 40:                        # >= 2 s of continuous speech
                segs.append((i, min(j, i + 120)))
            i = j
        else:
            i += 1
    if not segs:
        return x
    take = max(1, int(max_seconds / 4))
    pick = [segs[k] for k in np.linspace(0, len(segs) - 1, min(take, len(segs))).astype(int)]
    hop = int(0.05 * sr)
    parts = []
    for a, b in pick:
        seg = np.asarray(x[a * hop: b * hop], np.float64).copy()
        n = min(len(seg) // 4, int(0.02 * sr))
        if n:
            seg[:n] *= np.linspace(0, 1, n); seg[-n:] *= np.linspace(1, 0, n)
        parts.append(seg)
    return np.concatenate(parts)


def praat_voice(x, sr=SR, max_seconds=180.0):
    """Praat's voice measures on the speech in x, as in the Tessitura trainer: f0 (raw
    autocorrelation, 60-600 Hz), mean HNR (Sound_to_Harmonicity_ac, 75 Hz, 0.1, 4.5) and CPPS
    (PowerCepstrogram, 60-330 Hz peak search). None if Praat isn't available."""
    try:
        import parselmouth
        from parselmouth.praat import call
    except ImportError:
        return None
    from scipy.signal import resample_poly
    y = _speech_chunks(x, sr, max_seconds)
    if sr != 22050:                                                     # -> 22.05 kHz like the trainer
        from math import gcd
        g = gcd(22050, int(sr))
        y = resample_poly(y, 22050 // g, int(sr) // g)
    snd = parselmouth.Sound(np.ascontiguousarray(y, np.float64), sampling_frequency=22050.0)
    pitch = snd.to_pitch_ac(time_step=0.01, pitch_floor=60.0, pitch_ceiling=600.0)
    f0 = pitch.selected_array["frequency"]
    f0 = f0[f0 > 0]
    harm = snd.to_harmonicity_ac(0.01, 75.0, 0.1, 4.5)
    hv = harm.values[harm.values > -200]
    out = {"f0_median": round(float(np.median(f0)), 1) if len(f0) else None,
           "f0_p5": round(float(np.percentile(f0, 5)), 1) if len(f0) else None,
           "f0_p95": round(float(np.percentile(f0, 95)), 1) if len(f0) else None,
           "voiced_fraction": round(len(f0) / max(1, pitch.get_number_of_frames()), 3),
           "hnr_db": round(float(hv.mean()), 2) if len(hv) else None, "cpps_db": None,
           "seconds": round(len(y) / 22050, 1)}
    try:
        # the trainer's voice report: 10 ms cepstrogram, exponential-decay trend, least squares
        # ("Robust slow" fitting takes minutes on a long file for a ~0.5 dB difference)
        cep = call(snd, "To PowerCepstrogram", 60.0, 0.01, 5000.0, 50.0)
        out["cpps_db"] = round(float(call(cep, "Get CPPS", "yes", 0.02, 0.0005, 60.0, 330.0, 0.05, "parabolic",
                                          0.001, 0.05, "Exponential decay", "Least squares")), 2)
    except Exception as e:
        out["cpps_error"] = str(e).splitlines()[0][:200]
    return out


def measure_all(x, sr=SR, max_seconds=180.0):
    """Everything a profile compares: EQ curve, low end, HF extension, noise, Praat voice measures."""
    f, S = speech_psd(x, sr)
    voice = praat_voice(x, sr, max_seconds) or {}
    f0_lo, f0_med = voice.get("f0_p5") or 120.0, voice.get("f0_median") or 180.0
    mic = {"low_end_db": None if (le := low_end(f, S, f0_lo, f0_med)) is None else round(le, 1),
           "hf_extension_hz": round(hf_extension(f, S)), **noise_stats(x, sr)}
    return f, S, mic, voice


def _decode(src, start=None, end=None):
    args = [os.path.join(BIN, "ffmpeg"), "-loglevel", "error"]
    if start is not None:
        args += ["-ss", f"{start:.3f}"]
    if end is not None:
        args += ["-to", f"{end:.3f}"]
    args += ["-i", src, "-ac", "1", "-ar", str(SR), "-f", "f32le", "-"]
    r = subprocess.run(args, capture_output=True)
    if r.returncode != 0:
        raise RuntimeError(r.stderr.decode()[-800:])
    return np.frombuffer(r.stdout, np.float32).copy()


def fetch_source(src, log=print):
    """A soundgasm post URL -> its audio file (cached under profiles/sources), or a local path."""
    if not re.match(r"https?://", src):
        return src, None
    os.makedirs(os.path.join(PROFILES, "sources"), exist_ok=True)
    req = urllib.request.Request(src, headers={"User-Agent": "Mozilla/5.0"})
    page = urllib.request.urlopen(req, timeout=30).read().decode("utf-8", "replace")
    m = re.search(r"(https://media\.soundgasm\.net/sounds/[0-9a-f]+\.(?:m4a|mp3))", page)
    if not m:
        raise SystemExit("couldn't find the audio on that page")
    t = re.search(r'<div class="jp-title"[^>]*>([^<]*)<', page)
    title = t.group(1).strip() if t else src.rsplit("/", 1)[-1]
    out = os.path.join(PROFILES, "sources", m.group(1).rsplit("/", 1)[-1])
    if not os.path.exists(out):
        log(f"downloading {title[:70]} ...")
        req = urllib.request.Request(m.group(1), headers={"User-Agent": "Mozilla/5.0"})
        with urllib.request.urlopen(req, timeout=120) as r, open(out + ".part", "wb") as f:
            while True:
                b = r.read(1 << 20)
                if not b:
                    break
                f.write(b)
        os.replace(out + ".part", out)
    return out, title


def _voiced_bounds(x, sr, t0, t1, thr_db=14, gap=0.2):
    """Tighten [t0, t1] to voiced audio (frames > floor + thr_db) with a little air."""
    hop = int(0.02 * sr)
    seg = x[int(t0 * sr): int(t1 * sr)]
    n = len(seg) // hop
    db = 10 * np.log10((seg[: n * hop].reshape(n, hop) ** 2).mean(1) + 1e-12)
    floor = np.percentile(10 * np.log10((x[: len(x) // hop * hop].reshape(-1, hop) ** 2).mean(1) + 1e-12), 10)
    v = np.where(db > floor + thr_db)[0]
    if not len(v):
        return t0, t1
    return max(0.0, t0 + v[0] * 0.02 - gap), min(len(x) / sr, t0 + (v[-1] + 1) * 0.02 + gap + 0.3)


def find_outro(src, duration, log=print, phrases=("you've been listening", "thanks for listening",
                                                   "thank you for listening")):
    """Look in the last 90 s for a sign-off phrase; return (start, end) in seconds."""
    from .asr import transcribe
    tail0 = max(0.0, duration - 90.0)
    x = _decode(src, start=tail0)
    words = transcribe(x, SR, model="small.en", vad=False)
    toks = [(w["t0"], w["t1"], re.sub(r"[^a-z' ]", "", w["text"].lower()).strip()) for w in words]
    for k in range(len(toks) - 1, -1, -1):
        for ph in phrases:
            n = len(ph.split())
            got = " ".join(t[2] for t in toks[k: k + n])
            if got.startswith(ph):
                a, b = _voiced_bounds(x, SR, max(0.0, toks[k][0] - 1.0), len(x) / SR)
                # start at the phrase (not the line before it)
                a = max(a, toks[k][0] - 0.35)
                return tail0 + a, tail0 + b
    return None


def make(name, src, outro=None, log=print):
    """Build a profile from a reference release. outro: None | "auto" | "START-END" (seconds)."""
    path_, title = fetch_source(src, log=log)
    from .render import measure
    info = subprocess.run([os.path.join(BIN, "ffprobe"), "-v", "error", "-show_entries", "format=duration",
                           "-of", "csv=p=0", path_], capture_output=True, text=True).stdout.strip()
    duration = float(info)
    log(f"measuring the voice in {os.path.basename(path_)} ({duration / 60:.1f} min) ...")
    x = _decode(path_)
    curve = ltas(x)
    m = measure(path_)
    log("measuring the mic and voice (Praat: pitch, harmonicity, CPPS) ...")
    _, _, mic, voice = measure_all(x, SR, max_seconds=300.0)
    prof = {"name": name, "source": src, "title": title, "duration": round(duration, 2),
            "bands_hz": [round(float(b), 1) for b in BANDS],
            "voice_db": [None if np.isnan(v) else round(float(v), 2) for v in curve],
            "loudness": {"I": m["I"], "TP": m["TP"], "LRA": m["LRA"]}, "mic": mic, "voice": voice}
    old = load(name)
    if outro is None and old and old.get("outro"):
        prof["outro"] = old["outro"]                     # re-measuring keeps the outro already lifted
    if outro:
        if outro == "auto":
            se = find_outro(path_, duration, log=log)
            if not se:
                log("no sign-off phrase found in the last 90 s; pass --outro START-END")
        else:
            a, b = (float(v) for v in outro.split("-"))
            se = (a, b)
        if se:
            clip = _decode(path_, start=se[0], end=se[1])
            n = min(len(clip), int(0.02 * SR))
            clip[:n] *= np.linspace(0, 1, n)
            clip[-int(0.25 * SR):] *= np.linspace(1, 0, min(len(clip), int(0.25 * SR)))
            op = os.path.join(PROFILES, f"{name}-outro.wav")
            os.makedirs(PROFILES, exist_ok=True)
            sf.write(op, clip, SR, subtype="PCM_24")
            prof["outro"] = {"file": os.path.basename(op), "src_start": round(se[0], 2),
                             "src_end": round(se[1], 2), "seconds": round(len(clip) / SR, 2)}
            log(f"outro: {se[0]:.2f}-{se[1]:.2f} s -> {op}")
    os.makedirs(PROFILES, exist_ok=True)
    json.dump(prof, open(path(name), "w"), indent=1)
    log(f"profile '{name}': loudness {m['I']} LUFS, TP {m['TP']} dBTP, LRA {m['LRA']}")
    log("  " + describe(mic, voice))
    return prof


def describe(mic, voice):
    parts = []
    if voice.get("f0_median"):
        parts.append(f"pitch {voice['f0_p5']:.0f}-{voice['f0_p95']:.0f} Hz (median {voice['f0_median']:.0f})")
    if voice.get("hnr_db") is not None:
        parts.append(f"HNR {voice['hnr_db']:.1f} dB")
    if voice.get("cpps_db") is not None:
        parts.append(f"CPPS {voice['cpps_db']:.1f} dB")
    if mic.get("low_end_db") is not None:
        parts.append(f"below-voice {mic['low_end_db']:+.1f} dB")
    parts.append(f"HF to {mic.get('hf_extension_hz', 0) / 1000:.1f} kHz")
    parts.append("gated silence" if mic.get("gated") else f"noise floor {mic['noise_floor_dbfs']:.0f} dBFS (SNR {mic['snr_db']:.0f} dB)")
    return ", ".join(parts)


def chain_settings(raw, prof, sr=SR, log=None):
    """Cleanup settings that move the raw recording toward the profile's mic: the high-pass corner
    (bass roll-off) and how hard the denoiser works. Returns (settings, report)."""
    pm, pv = prof.get("mic") or {}, prof.get("voice") or {}
    f, S, mic, voice = measure_all(raw, sr, max_seconds=120.0)
    f0_lo = voice.get("f0_p5") or pv.get("f0_p5") or 120.0
    f0_med = voice.get("f0_median") or pv.get("f0_median") or 180.0
    st = {"highpass": 75.0, "nr": 12.0}
    rep = {"raw": {"mic": mic, "voice": voice}}
    if pm.get("low_end_db") is not None and mic.get("low_end_db") is not None:
        fc, after = match_highpass(f, S, f0_lo, f0_med, pm["low_end_db"])
        st["highpass"] = fc
        rep["low_end"] = {"release_db": pm["low_end_db"], "raw_db": mic["low_end_db"], "after_db": after, "corner_hz": fc}
    if pm.get("snr_db") is not None and mic.get("snr_db") is not None:
        want = min(pm["snr_db"], 60.0)                 # a gated release says "very quiet", not "infinitely"
        # easing off is free; pushing harder than ~2 dB past the default starts to colour the
        # voice (afftdn's watery artifacts), which the EQ match then can't fully undo
        st["nr"] = round(float(np.clip(12.0 + (want - mic["snr_db"]), 8.0, 14.0)), 1)
        rep["noise"] = {"release_snr_db": pm["snr_db"], "raw_snr_db": mic["snr_db"], "nr_db": round(st["nr"], 1)}
    if log:
        lo = rep.get("low_end")
        if lo:
            log(f"mic profile '{prof['name']}': below-voice energy {lo['raw_db']:+.1f} dB (release {lo['release_db']:+.1f}) "
                f"-> high-pass at {lo['corner_hz']:.0f} Hz ({lo['after_db']:+.1f} dB)")
        nz = rep.get("noise")
        if nz:
            log(f"  SNR {nz['raw_snr_db']:.0f} dB (release {nz['release_snr_db']:.0f}) -> denoise {nz['nr_db']:.0f} dB")
    return st, rep


# ---------------------------------------------------------------------------
# applying

def correction(cur, prof):
    """Per-band EQ (dB) moving `cur` onto the profile's curve, smoothed and limited."""
    tgt = np.array([np.nan if v is None else v for v in prof["voice_db"]], float)
    d = tgt - cur
    d = np.where(np.isfinite(d), d, 0.0)
    # 1/2-octave smoothing (3 bands either side at 1/6 octave)
    k = np.ones(3) / 3
    d = np.convolve(np.pad(d, 1, mode="edge"), k, mode="valid")
    d = np.clip(d, -MAX_DB, MAX_DB)
    d = np.where(BANDS < 80, np.minimum(d, 0.0), d)          # never boost rumble
    d = np.where(BANDS > 7000, np.clip(d, -3.0, 2.0), d)      # lossy references are unreliable up here
    return d


def fir(corr_db, numtaps=2047, sr=SR):
    from scipy.signal import firwin2
    nyq = sr / 2
    fr = np.concatenate([[0.0], BANDS / nyq, [1.0]])
    g = 10 ** (np.concatenate([[corr_db[0]], corr_db, [corr_db[-1]]]) / 20)
    return firwin2(numtaps, fr, g).astype(np.float32)


def eq_match(x, prof, sr=SR, amount=1.0, log=None):
    """Return (x matched to the profile, report dict). amount scales the correction (0..1)."""
    from scipy.signal import oaconvolve
    cur = ltas(x, sr)
    corr = correction(cur, prof) * float(amount)
    h = fir(corr, sr=sr)
    d = (len(h) - 1) // 2
    y = oaconvolve(x, h, mode="full")[d: d + len(x)].astype(np.float32)
    after = ltas(y, sr)
    tgt = np.array([np.nan if v is None else v for v in prof["voice_db"]], float)
    band = (BANDS >= 100) & (BANDS <= 10000)
    err0 = float(np.sqrt(np.nanmean((cur - tgt)[band] ** 2)))
    err1 = float(np.sqrt(np.nanmean((after - tgt)[band] ** 2)))
    rep = {"before_db": round(err0, 2), "after_db": round(err1, 2),
           "max_boost": round(float(corr.max()), 1), "max_cut": round(float(corr.min()), 1)}
    if log:
        log(f"mic profile '{prof['name']}': voice off by {err0:.1f} dB rms (100 Hz-10 kHz) -> {err1:.1f} dB "
            f"(EQ {rep['max_cut']:+.1f}..{rep['max_boost']:+.1f} dB)")
    return y, rep
