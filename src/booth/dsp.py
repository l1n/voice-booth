"""The few signal-processing routines Booth needs, in numpy (scipy is ~100 MB with the OpenBLAS
and Fortran runtime it brings, for six functions). Each matches its scipy.signal namesake's
defaults; tests/dsp_test.py checks them against scipy where it's installed."""
from math import gcd

import numpy as np
from numpy.lib.stride_tricks import sliding_window_view


def _fast_len(n):
    """The smallest 2^a 3^b 5^c >= n (sizes the FFT is fast at)."""
    best = 1 << max(0, (n - 1).bit_length())
    p5 = 1
    while p5 < best:
        p35 = p5
        while p35 < best:
            q = -(-n // p35)
            c = (1 << max(0, (q - 1).bit_length())) * p35
            best = min(best, c)
            p35 *= 3
        p5 *= 5
    return best


def oaconvolve(x, h):
    """Full linear convolution of 1-D x with h by overlap-add (scipy.signal.oaconvolve, mode
    "full"), in blocks so a long recording doesn't need one giant FFT."""
    x, h = np.asarray(x), np.asarray(h)
    dt = np.result_type(x.dtype, h.dtype, np.float32)
    n_out = len(x) + len(h) - 1
    if len(x) == 0 or len(h) == 0:
        return np.zeros(max(n_out, 0), dt)
    block = max(4 * len(h), 1 << 15)
    nfft = _fast_len(block + len(h) - 1)
    block = nfft - len(h) + 1
    H = np.fft.rfft(h.astype(np.float64), nfft)
    out = np.zeros(n_out, dt)
    for s in range(0, len(x), block):
        seg = x[s:s + block].astype(np.float64)
        y = np.fft.irfft(np.fft.rfft(seg, nfft) * H, nfft)[:len(seg) + len(h) - 1]
        out[s:s + len(y)] += y.astype(dt)
    return out


def firwin(numtaps, cutoff, beta=5.0):
    """Low-pass FIR by the window method (scipy.signal.firwin with a Kaiser window), cutoff as a
    fraction of Nyquist, scaled to unity gain at DC."""
    m = np.arange(numtaps) - (numtaps - 1) / 2
    h = cutoff * np.sinc(cutoff * m) * np.kaiser(numtaps, beta)
    return h / h.sum()


def firwin2(numtaps, freq, gain):
    """FIR with an arbitrary response by frequency sampling (scipy.signal.firwin2 defaults:
    Hamming window, freq as a fraction of Nyquist from 0 to 1)."""
    freq = np.array(freq, float)
    gain = np.asarray(gain, float)
    nfreqs = 1 + 2 ** int(np.ceil(np.log2(numtaps)))
    eps = np.finfo(float).eps
    for k in range(len(freq) - 1):                       # a step: nudge apart, as scipy does
        if freq[k] == freq[k + 1]:
            freq[k] -= eps
            freq[k + 1] += eps
    x = np.linspace(0.0, 1.0, nfreqs)
    fx = np.interp(x, freq, gain) * np.exp(-(numtaps - 1) / 2.0 * 1j * np.pi * x)
    return np.fft.irfft(fx)[:numtaps] * np.hamming(numtaps)


def resample_poly(x, up, down):
    """Polyphase resampling by up/down along axis 0 (scipy.signal.resample_poly with its default
    Kaiser-windowed FIR), computing only the output samples, phase by phase."""
    x = np.asarray(x)
    if x.ndim == 2:
        return np.stack([resample_poly(x[:, c], up, down) for c in range(x.shape[1])], axis=1)
    g = gcd(int(up), int(down))
    up, down = int(up) // g, int(down) // g
    if up == down == 1:
        return x.astype(np.float64)
    n_out = -(-len(x) * up // down)
    half_len = 10 * max(up, down)
    h = firwin(2 * half_len + 1, 1.0 / max(up, down)) * up
    n_pre_pad = down - half_len % down                   # centres the output, as scipy does
    n_pre_remove = (half_len + n_pre_pad) // down
    h = np.concatenate([np.zeros(n_pre_pad), h])
    # y[j] = sum_n x[n] h[j*down - n*up]: for output j the taps are h[p + q*up], p = j*down % up
    Q = -(-len(h) // up)
    hp = np.zeros(Q * up)
    hp[:len(h)] = h
    taps = hp.reshape(Q, up).T[:, ::-1]                  # taps[p, r] = h[p + (Q-1-r)*up]
    xpad = np.concatenate([np.zeros(Q - 1), x.astype(np.float64), np.zeros(2 * Q)])
    win = sliding_window_view(xpad, Q)                   # win[n] = xpad[n : n+Q]
    t = np.arange(n_pre_remove, n_pre_remove + n_out, dtype=np.int64) * down
    n0, ph = t // up, t % up
    out = np.empty(n_out)
    step = max(1, (1 << 22) // Q)
    for s in range(0, n_out, step):
        sl = slice(s, s + step)
        out[sl] = np.einsum("ij,ij->i", win[n0[sl]], taps[ph[sl]])
    return out


def resample(x, sr_from, sr_to):
    """x at sr_from -> sr_to (polyphase, exact ratio)."""
    sr_from, sr_to = int(sr_from), int(sr_to)
    g = gcd(sr_to, sr_from)
    return resample_poly(x, sr_to // g, sr_from // g)


def stft(x, fs, nperseg, noverlap):
    """Short-time Fourier transform with a periodic Hann window, no padding or boundary extension,
    'spectrum' scaling (scipy.signal.stft(..., window="hann", padded=False, boundary=None)).
    Returns f, t, Z with Z[freq, frame]."""
    x = np.asarray(x, np.float64)
    hop = nperseg - noverlap
    win = 0.5 - 0.5 * np.cos(2 * np.pi * np.arange(nperseg) / nperseg)
    n = 1 + (len(x) - nperseg) // hop if len(x) >= nperseg else 0
    frames = sliding_window_view(x, nperseg)[::hop][:n] if n else np.zeros((0, nperseg))
    Z = (np.fft.rfft(frames * win, axis=-1) / win.sum()).T
    return np.fft.rfftfreq(nperseg, 1.0 / fs), (np.arange(n) * hop + nperseg / 2) / fs, Z


def butter(order, wn, btype="low", fs=None):
    """Digital Butterworth filter (b, a) like scipy.signal.butter(..., output="ba"): wn in Hz with
    fs, else as a fraction of Nyquist; btype low, high or band (wn = [lo, hi])."""
    wn = np.atleast_1d(np.asarray(wn, float))
    if fs is not None:
        wn = 2 * wn / fs
    m = np.arange(-order + 1, order, 2)
    p = -np.exp(1j * np.pi * m / (2 * order))            # analog prototype poles
    z = np.array([], complex)
    k = 1.0
    w = 4.0 * np.tan(np.pi * wn / 2.0)                   # pre-warped (internal fs = 2)
    if btype in ("low", "lowpass"):
        z, p, k = z * w[0], p * w[0], k * w[0] ** len(p)
    elif btype in ("high", "highpass"):
        k = k * np.real(np.prod(-z) / np.prod(-p))
        z, p = np.zeros(len(p), complex), w[0] / p
    elif btype in ("band", "bandpass"):
        wo, bw = np.sqrt(w[0] * w[1]), w[1] - w[0]
        pl = p * bw / 2
        p = np.concatenate([pl + np.sqrt(pl ** 2 - wo ** 2), pl - np.sqrt(pl ** 2 - wo ** 2)])
        z = np.zeros(order, complex)
        k = k * bw ** order
    else:
        raise ValueError(btype)
    fs2 = 4.0                                            # bilinear transform
    degree = len(p) - len(z)
    kz = k * np.real(np.prod(fs2 - z) / np.prod(fs2 - p))
    zz = np.concatenate([(fs2 + z) / (fs2 - z), -np.ones(degree)])
    pz = (fs2 + p) / (fs2 - p)
    return np.real(kz * np.poly(zz)), np.real(np.poly(pz))


def lfilter(b, a, x):
    """Causal IIR filtering from rest (scipy.signal.lfilter / sosfilt on the same filter): the
    impulse response, from the frequency response, trimmed where it has died away, then
    convolved. Fine for the short, stable filters Booth uses."""
    n = 1 << 17
    ir = np.fft.irfft(np.fft.rfft(b, n) / np.fft.rfft(a, n), n)
    big = np.nonzero(np.abs(ir) > 1e-10 * np.abs(ir).max())[0]
    ir = ir[:big[-1] + 1]
    x = np.asarray(x)
    return oaconvolve(x.astype(np.float64), ir)[:len(x)]
