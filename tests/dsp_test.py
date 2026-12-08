"""booth.dsp against scipy.signal (which the dev runtime still has; the app doesn't ship it).
   run: booth's python -I tests/dsp_test.py"""
import os, sys
import numpy as np
sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src"))
from booth import dsp
try:
    import scipy.signal as ss
except ImportError:
    print("SKIP (no scipy here to compare with)"); raise SystemExit(0)

rng = np.random.default_rng(7)
x = rng.standard_normal(48000 * 3).astype(np.float32)
bad = 0
count = 0
def check(name, got, want, tol):
    global bad, count
    count += 1
    got, want = np.asarray(got, float), np.asarray(want, float)
    err = np.max(np.abs(got - want)) / max(1e-12, np.max(np.abs(want))) if got.shape == want.shape else np.inf
    ok = err < tol
    bad += not ok
    print(f"  {'ok  ' if ok else 'FAIL'} {name}: rel err {err:.1e}" + ("" if got.shape == want.shape else f" shapes {got.shape} vs {want.shape}"))

for sr_from, sr_to in [(44100, 48000), (48000, 16000), (44100, 16000), (48000, 22050), (22050, 48000), (8000, 48000)]:
    g = np.gcd(sr_from, sr_to)
    check(f"resample_poly {sr_from}->{sr_to}", dsp.resample_poly(x, sr_to // g, sr_from // g),
          ss.resample_poly(x.astype(float), sr_to // g, sr_from // g), 1e-9)
st = rng.standard_normal((30000, 2))
check("resample_poly stereo", dsp.resample_poly(st, 160, 147), ss.resample_poly(st, 160, 147), 1e-9)
h = rng.standard_normal(2047)
check("oaconvolve", dsp.oaconvolve(x.astype(float), h), ss.oaconvolve(x.astype(float), h, mode="full"), 1e-9)
check("oaconvolve short h", dsp.oaconvolve(x[:1000].astype(float), h[:5]), np.convolve(x[:1000].astype(float), h[:5]), 1e-9)
fr = np.array([0, 0.01, 0.05, 0.2, 0.2, 0.5, 1.0])
gn = np.array([0.5, 1.0, 2.0, 1.5, 0.8, 0.3, 0.3])
check("firwin2", dsp.firwin2(2047, fr, gn), ss.firwin2(2047, fr, gn), 1e-9)
check("firwin", dsp.firwin(321, 1 / 160), ss.firwin(321, 1 / 160, window=("kaiser", 5.0)), 1e-9)
f1, t1, Z1 = dsp.stft(x, 48000, 4096, 4096 - 1024)
f2, t2, Z2 = ss.stft(x.astype(float), 48000, nperseg=4096, noverlap=4096 - 1024, window="hann", padded=False, boundary=None)
check("stft", np.abs(Z1), np.abs(Z2), 1e-9); check("stft f/t", np.r_[f1, t1], np.r_[f2, t2], 1e-12)
for args, kw in [((4, 1500, "highpass"), {"fs": 48000}), ((4, 900, "lowpass"), {"fs": 48000}),
                 ((2, [800, 9000], "bandpass"), {"fs": 48000}), ((2, 2200 / 24000, "low"), {})]:
    b, a = dsp.butter(*args, **kw)
    bs, as_ = ss.butter(*args, **kw, output="ba")
    check(f"butter {args[2]} coefficients", np.r_[b, a], np.r_[bs, as_], 1e-9)
    check(f"butter {args[2]} filtering", dsp.lfilter(b, a, x), ss.sosfilt(ss.butter(*args, **kw, output="sos"), x.astype(float)), 1e-7)
print(f"{count - bad}/{count} pass")
raise SystemExit(1 if bad else 0)
