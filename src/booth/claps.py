"""Hand-clap detection for retake markers.

A clap is a loud, bright, broadband transient that rises in a few ms and decays
quickly. Speech plosives are low-frequency, mouth clicks are quiet, and smooches
are quieter and have a voiced tail, so the features below separate them well.

A clap also has to be *louder than the performer's speech peaks*: a real retake clap
near the mic is well above the voice, while mouse/lip/tongue clicks and bumps that
pass the shape tests are not. Clicks are also almost all treble (nothing below
~900 Hz); a clap has body there, so a very lopsided spectrum is rejected.

Each detection is graded:
  strong  -> a take boundary if a re-read follows (then the clap and the flub are cut)
  certain -> strong and far above the voice: a boundary even without a re-read
  weak    -> only makes a backward jump cheaper for the aligner (harmless if wrong)
"""
import numpy as np
from scipy.signal import butter, sosfilt

HOP_S = 0.0025  # 2.5 ms analysis hop


def _frames(sig, hop, n):
    return sig[: n * hop].reshape(n, hop)


def features(x, sr):
    x = np.asarray(x, dtype=np.float32)
    hop = max(1, int(sr * HOP_S))
    n = len(x) // hop
    if n < 200:
        return None
    hp = sosfilt(butter(4, 1500, "highpass", fs=sr, output="sos"), x)
    lp = sosfilt(butter(4, 900, "lowpass", fs=sr, output="sos"), x)
    r_hp = np.sqrt((_frames(hp, hop, n) ** 2).mean(1) + 1e-14)
    r_lp = np.sqrt((_frames(lp, hop, n) ** 2).mean(1) + 1e-14)
    pk = np.abs(_frames(x, hop, n)).max(1)
    return {
        "hop": hop, "n": n,
        "L_hp": 20 * np.log10(r_hp), "L_lp": 20 * np.log10(r_lp),
        "pk_db": 20 * np.log10(pk + 1e-9),
    }


def detect(x, sr, min_gap=0.35, abs_floor_db=-38.0, ref_loud_db=None):
    """ref_loud_db: loudness (vs. speech) of the performer's calibration claps, if known;
    the strong threshold is then set relative to it."""
    f = features(x, sr)
    if f is None:
        return []
    L, Llp, n = f["L_hp"], f["L_lp"], f["n"]
    fps = 1.0 / HOP_S
    # Level of "loud speech" in the bright band, to judge how loud a transient is.
    speech_ref = np.percentile(L, 99.0)
    noise_ref = np.percentile(L, 10.0)
    # loudest speech: 99.5th percentile of 10 ms peaks over voiced audio
    k10 = max(1, int(round(0.010 / HOP_S)))
    p10 = f["pk_db"][: n // k10 * k10].reshape(-1, k10).max(1)
    voiced = p10[p10 > np.percentile(p10, 30) + 12]
    speech_pk = float(np.percentile(voiced, 99.5)) if len(voiced) > 50 else float(np.percentile(p10, 99.5))

    def win(a, i0, i1):
        i0, i1 = max(0, i0), min(n, i1)
        return a[i0:i1] if i1 > i0 else np.array([noise_ref])

    pre_a, pre_b = int(0.060 * fps), int(0.008 * fps)     # 60..8 ms before
    dec_a, dec_b = int(0.080 * fps), int(0.160 * fps)     # 80..160 ms after
    cands = []
    # only consider frames that are local maxima and above the absolute floor
    loc = np.where((L[1:-1] >= L[:-2]) & (L[1:-1] > L[2:]) & (L[1:-1] > abs_floor_db))[0] + 1
    for i in loc:
        pre = win(L, i - pre_a, i - pre_b).max()
        rise = L[i] - pre
        if rise < 12.0:
            continue
        decay = L[i] - np.median(win(L, i + dec_a, i + dec_b))
        ctr = slice(max(0, i - 4), min(n, i + 5))
        bright = (L[ctr].max()) - (Llp[ctr].max())
        loud = L[i] - speech_ref
        over = float(f["pk_db"][ctr].max()) - speech_pk         # peak vs. loudest speech
        score = (min(rise, 30) / 30) * 0.35 + (min(max(decay, 0), 30) / 30) * 0.35 \
            + (np.clip(bright + 6, 0, 12) / 12) * 0.15 + (np.clip(loud + 6, 0, 12) / 12) * 0.15
        strong_loud = 3.0 if ref_loud_db is None else min(3.0, ref_loud_db - 8.0)
        strong = rise >= 18 and decay >= 16 and -3 <= bright <= 30 and loud >= strong_loud and over >= 6
        weak = rise >= 15 and decay >= 12 and -6 <= bright <= 34 and loud >= strong_loud - 4 and over >= 0
        if strong or weak:
            cands.append({"t": round(i * HOP_S, 4), "score": round(float(score), 3),
                          "rise_db": round(float(rise), 1), "decay_db": round(float(decay), 1),
                          "bright_db": round(float(bright), 1), "loud_db": round(float(loud), 1),
                          "over_speech_db": round(over, 1),
                          "strength": "strong" if strong else "weak",
                          "certain": bool(strong and over >= 10)})
    # non-maximum suppression within min_gap (double claps -> one marker)
    cands.sort(key=lambda c: -c["score"])
    kept = []
    for c in cands:
        if all(abs(c["t"] - k["t"]) >= min_gap for k in kept):
            kept.append(c)
    kept.sort(key=lambda c: c["t"])
    for c in kept:  # extent to excise: brief pre-roll, reverb tail
        c["t0"], c["t1"] = round(max(0.0, c["t"] - 0.015), 4), round(c["t"] + 0.22, 4)
    return kept


def synth_clap(sr, amp=0.7, seed=0):
    """Synthetic clap for tests: band-limited noise burst with a fast decay + room tail."""
    rng = np.random.default_rng(seed)
    n = int(0.25 * sr)
    t = np.arange(n) / sr
    env = np.exp(-t / 0.012) + 0.03 * np.exp(-t / 0.08)
    env[: int(0.0015 * sr)] *= np.linspace(0, 1, int(0.0015 * sr))
    noise = sosfilt(butter(2, [800, 9000], "bandpass", fs=sr, output="sos"), rng.standard_normal(n))
    s = noise * env
    return (amp * s / np.abs(s).max()).astype(np.float32)
