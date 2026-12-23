"""Rendering: assemble the edited voice, clean it up, mix SFX, master to target loudness."""
import json, os, subprocess, tempfile, time
import numpy as np
import soundfile as sf

from . import progress
from .asr import BIN
from .process import list_sessions, load_audio

SR = 48000
FFMPEG = os.path.join(BIN, "ffmpeg")


def _snap_quiet(x, sr, t, lo, hi, win=0.06, frame=0.005):
    """Move a cut point to the quietest 5 ms frame within +-win, staying inside [lo, hi]."""
    a, b = max(lo, t - win), min(hi, t + win)
    i0, i1 = int(a * sr), int(b * sr)
    hop = int(frame * sr)
    n = (i1 - i0) // hop
    if n < 2:
        return t
    e = (x[i0: i0 + n * hop].reshape(n, hop) ** 2).mean(1)
    return a + (int(np.argmin(e)) + 0.5) * frame


def _room_tone(x, sess, seconds):
    """Loop the session's room tone (or its quietest second) to fill a lead-in."""
    rt = sess.get("roomtone")
    if rt and rt[1] - rt[0] > 0.5:
        src = x[int((rt[0] + 0.2) * SR): int(rt[1] * SR)]
    else:
        hop = int(0.05 * SR)
        n = len(x) // hop
        e = (x[: n * hop].reshape(n, hop) ** 2).mean(1)
        w = 20
        k = int(np.argmin(np.convolve(e, np.ones(w), "valid"))) if n > w else 0
        src = x[k * hop: (k + w) * hop]
    if len(src) < 100:
        return np.zeros(int(seconds * SR), np.float32)
    out = _loop_fill(src.astype(np.float32), int(seconds * SR), xf=0.2)
    return _fade(out, 0.3, 0.05)


def assemble_voice(project, analysis, fade=0.012):
    """Concatenate EDL segments (with short fades at every cut) into one mono track."""
    sessions = list_sessions(project)
    cache = {}
    out = []
    for e in analysis["edl"]:
        if e["session"] not in cache:
            x, sr = load_audio(sessions[e["session"]]["audio"])
            if sr != SR:
                from .dsp import resample_poly
                x, sr = resample_poly(x, SR, sr).astype(np.float32), SR
            cache[e["session"]] = x
        x = cache[e["session"]]
        dur = len(x) / SR
        if e.get("roomtone"):
            out.append(_room_tone(x, sessions[e["session"]], e["src_t1"] - e["src_t0"]))
            continue
        t0 = _snap_quiet(x, SR, e["src_t0"], 0, dur)
        t1 = _snap_quiet(x, SR, e["src_t1"], 0, dur)
        seg = x[int(t0 * SR): int(t1 * SR)].copy()
        nf = min(int(fade * SR), len(seg) // 2)
        if nf > 0:
            ramp = np.sin(np.linspace(0, np.pi / 2, nf)) ** 2
            seg[:nf] *= ramp
            seg[-nf:] *= ramp[::-1]
        out.append(seg)
    return (np.concatenate(out) if out else np.zeros(1, np.float32)), cache


def ffmpeg(args, log=None, on_progress=None, total=None):
    """Run ffmpeg; with on_progress + total (seconds of output), report 0..1 as it goes."""
    if not on_progress or not total:
        r = subprocess.run([FFMPEG, "-hide_banner", "-loglevel", "error", "-y"] + args,
                           capture_output=True, text=True)
        if r.returncode != 0:
            raise RuntimeError("ffmpeg failed: " + r.stderr[-1500:])
        return r
    p = subprocess.Popen([FFMPEG, "-hide_banner", "-loglevel", "error", "-y", "-nostats",
                          "-progress", "pipe:1"] + args,
                         stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, bufsize=1)
    for line in p.stdout:
        if line.startswith("out_time_us=") and line[12:].strip().lstrip("-").isdigit():
            on_progress(int(line[12:]) / 1e6 / total)
    err = p.stderr.read()
    if p.wait() != 0:
        raise RuntimeError("ffmpeg failed: " + err[-1500:])
    on_progress(1.0)
    return p


# ---------------------------------------------------------------------------
# Voice cleanup + mastering (ffmpeg filter graph)

import re as _re


def measure(path):
    """Integrated loudness (LUFS) and true peak (dBTP) of a file, via ebur128."""
    r = subprocess.run([FFMPEG, "-hide_banner", "-i", path, "-af",
        "ebur128=peak=true:framelog=verbose", "-f", "null", "-"], capture_output=True, text=True)
    def last(pat):
        m = _re.findall(pat, r.stderr)
        return float(m[-1]) if m else None
    return {"I": last(r"I:\s*(-?\d+\.?\d*)\s*LUFS"),
            "TP": last(r"Peak:\s*(-?\d+\.?\d*)\s*dBFS"),
            "LRA": last(r"LRA:\s*(-?\d+\.?\d*)\s*LU")}


def _codec(fmt, hq=False):
    return (["-c:a", "libmp3lame", "-q:a", "0" if hq else "2"] if fmt == "mp3" else
            ["-c:a", "libopus", "-b:a", "96k"] if fmt == "opus" else
            ["-c:a", "aac", "-b:a", "256k", "-movflags", "+faststart"] if fmt == "m4a" else
            ["-c:a", "flac", "-sample_fmt", "s32"] if fmt == "flac" else ["-c:a", "pcm_s24le"])


def _duration(path):
    try:
        return sf.info(path).duration
    except Exception:
        return None


def normalize_to(in_path, out_path, target_I, target_TP, log=None, tol_I=0.3, tol_TP=0.05,
                 on_progress=None, hq=False, meta=None):
    """Gain to the integrated target + oversampled true-peak limiting, then VERIFY the
    actual encoded file and correct (gain / limiter ceiling) until both targets hold.
    Lossy encoding and resampling can add intersample peaks, so we measure the output."""
    rep = on_progress or (lambda f, d=None: None)
    total = _duration(in_path)
    rep(0.0, "measuring loudness")
    m = measure(in_path)
    gain = max(min((target_I - m["I"]) if m["I"] is not None else 0.0, 30.0), -30.0)
    ceil_db = target_TP
    v = None
    passes = 6
    for attempt in range(passes):
        if attempt == passes - 1 and v is not None and not (v["TP"] is None or v["TP"] <= target_TP + tol_TP):
            # still over after the correction passes: the peak ceiling is the hard limit, so
            # give up a little loudness instead of shipping a master that clips on playback
            gain -= max(0.0, v["TP"] - target_TP) + 0.3
        # passes usually stop at 1-2; give the first ~75% of the bar, later ones the rest
        lo = 0.1 + (0.0 if attempt == 0 else 0.6 + 0.06 * attempt)
        hi = 0.75 if attempt == 0 else min(1.0, lo + 0.06)
        lo = min(lo, 0.94)
        af = (f"volume={gain:.3f}dB,aresample={SR*4},"
              f"alimiter=limit={10 ** (ceil_db / 20):.5f}:attack=5:release=60:asc=1:level=false,"
              f"aresample={SR}")
        label = "limiting + encoding" + (f" (correction pass {attempt + 1})" if attempt else "")
        tags = [a for k, v in (meta or {}).items() for a in ("-metadata", f"{k}={v}")]
        if meta and _ext(out_path) == "mp3":
            tags += ["-id3v2_version", "3", "-write_id3v1", "1"]          # the most widely read ID3
        ffmpeg(["-i", in_path, "-af", af, "-ar", str(SR)] + _codec(_ext(out_path), hq) + tags + [out_path], log,
               on_progress=lambda f, a=lo, b=hi, l=label: rep(a + (b - a) * 0.8 * f, l), total=total)
        rep(lo + (hi - lo) * 0.8, "verifying loudness")
        v = measure(out_path)
        ok_I = v["I"] is None or abs(v["I"] - target_I) <= tol_I
        ok_TP = v["TP"] is None or v["TP"] <= target_TP + tol_TP
        if ok_I and ok_TP:
            break
        if attempt == passes - 1:
            break
        if not ok_TP:
            ceil_db -= (v["TP"] - target_TP) + 0.2
        if not ok_I and ok_TP:
            gain += target_I - v["I"]           # loudness only moves once the peaks are in
    rep(1.0)
    v = dict(v, gain_db=round(gain, 3), ceiling_db=round(ceil_db, 3))
    if log:
        log(f"master: {m['I']} -> {v['I']} LUFS, TP {v['TP']} dBTP  (gain {gain:+.1f} dB, "
            f"ceiling {ceil_db:.1f} dB, {attempt + 1} pass{'es' if attempt else ''})")
    return v


def _ext(path):
    e = os.path.splitext(path)[1].lstrip(".").lower()
    return e if e in ("mp3", "opus", "wav", "m4a", "flac") else "wav"


def voice_chain(highpass=75.0, nr=12.0):
    """The cleanup chain with a given bass roll-off (2-pole high-pass, Hz) and denoise depth (dB)."""
    return VOICE_CHAIN.replace("highpass=f=75:poles=2", f"highpass=f={highpass:.1f}:poles=2") \
                      .replace("afftdn=nf=-25:nt=w", f"afftdn=nf=-25:nr={nr:.1f}:nt=w")


VOICE_CHAIN = ("highpass=f=75:poles=2,afftdn=nf=-25:nt=w,deesser=i=0.4,"
               "acompressor=threshold=-20dB:ratio=2.5:attack=8:release=160:makeup=2:knee=6,"
               "equalizer=f=180:t=q:w=1.2:g=-1.5,equalizer=f=5500:t=q:w=2:g=1.5")


def clean_and_master(in_wav, out_path, roomtone_wav=None, target_I=-16.0, target_TP=-1.5,
                     target_LRA=11.0, hp=75, nr_db=12, deess=True, log=None):
    with tempfile.TemporaryDirectory() as td:
        stage1 = os.path.join(td, "s1.wav")
        ffmpeg(["-i", in_wav, "-af", VOICE_CHAIN, "-ar", str(SR), "-ac", "1",
                "-c:a", "pcm_s24le", stage1], log,
               on_progress=progress.sub(0.05, 0.4), total=_duration(in_wav))
        normalize_to(stage1, out_path, target_I, target_TP, log, on_progress=progress.sub(0.4, 1.0))
    return out_path



def _frame_db(x, hop_s=0.05):
    hop = int(hop_s * SR)
    n = len(x) // hop
    if n < 2:
        return None, hop
    return 10 * np.log10((x[: n * hop].reshape(n, hop) ** 2).mean(1) + 1e-12), hop


def _active_rms_norm(x, target_db=-18.0):
    """Scale so the MEDIAN active 50 ms frame sits at target_db. Median (not mean of the
    loud half) so one big splat in a clip doesn't leave the rest of it far too quiet."""
    e, _ = _frame_db(x)
    if e is None:
        return x
    act = e[e > np.percentile(e, 90) - 30]
    med = np.median(act) if len(act) else np.median(e)
    return x * 10 ** ((target_db - med) / 20)


def steadiness(x):
    """Fraction of 0.5 s windows within +-6 dB of the clip's median level (1 = even bed)."""
    e, _ = _frame_db(x, 0.5)
    if e is None or len(e) < 3:
        return 0.0
    act = e[e > np.max(e) - 40]
    return float((np.abs(act - np.median(act)) <= 6).mean()) if len(act) else 0.0


def _tame_bursts(x, over_db=8.0):
    """Pull 50 ms frames that jump > over_db above the median back down (smoothly)."""
    e, hop = _frame_db(x)
    if e is None:
        return x
    med = np.median(e[e > np.percentile(e, 90) - 30])
    g_db = np.minimum(0.0, (med + over_db) - e)
    g_db = np.convolve(g_db, np.ones(5) / 5, "same")           # smooth ~250 ms
    g = np.repeat(10 ** (g_db / 20), hop)
    g = np.concatenate([g, np.full(len(x) - len(g), g[-1] if len(g) else 1.0)])
    return (x * g).astype(np.float32)


_CLIPS = {}


def _load_clip(path, rate=1.0, cache_dir=None):
    key = (path, round(rate, 3))
    if key in _CLIPS:
        return _CLIPS[key]
    src = path
    if abs(rate - 1.0) > 1e-3:
        cache_dir = cache_dir or tempfile.gettempdir()
        os.makedirs(cache_dir, exist_ok=True)
        src = os.path.join(cache_dir, os.path.splitext(os.path.basename(path))[0] + f"_x{rate:.3f}.wav")
        if not os.path.exists(src):
            ffmpeg(["-i", path, "-af", f"atempo={rate:.4f}", "-ar", str(SR), "-ac", "1", src])
    tmp = None
    if not src.endswith(".wav"):
        tmp = os.path.join(tempfile.gettempdir(), f"booth_clip_{abs(hash(src))}.wav")
        ffmpeg(["-i", src, "-ar", str(SR), "-ac", "1", tmp])
        src = tmp
    x, sr = sf.read(src, dtype="float32", always_2d=True)
    x = _active_rms_norm(x.mean(1))
    if tmp:
        os.remove(tmp)
    _CLIPS[key] = x
    return x


def _active_region(x, below_db=20.0):
    """Trim leading/trailing stretches more than `below_db` under the clip's active level,
    so loops don't carry a quiet intro/outro into every repetition."""
    hop = int(0.05 * SR)
    n = len(x) // hop
    if n < 4:
        return x
    e = 10 * np.log10((x[: n * hop].reshape(n, hop) ** 2).mean(1) + 1e-12)
    ref = np.percentile(e, 75)
    live = np.where(e > ref - below_db)[0]
    if len(live) == 0:
        return x
    a, b = live[0] * hop, (live[-1] + 1) * hop
    return x[a:b] if b - a > SR else x


def _loop_fill(clip, n, xf=0.3):
    if len(clip) >= n:
        return clip[:n].copy()
    nx = min(int(xf * SR), len(clip) // 3)
    ramp = np.sin(np.linspace(0, np.pi / 2, nx)) ** 2 if nx > 0 else np.array([])
    out = clip.copy()
    while len(out) < n:
        nxt = clip.copy()
        if nx > 0:
            out[-nx:] = out[-nx:] * ramp[::-1] + nxt[:nx] * ramp
            out = np.concatenate([out, nxt[nx:]])
        else:
            out = np.concatenate([out, nxt])
    return out[:n]


def _fade(seg, fin, fout):
    for n, rev in ((int(fin * SR), False), (int(fout * SR), True)):
        n = min(n, len(seg) // 2)
        if n > 0:
            r = np.sin(np.linspace(0, np.pi / 2, n)) ** 2
            if rev:
                seg[-n:] *= r[::-1]
            else:
                seg[:n] *= r
    return seg


_ANGLES = [-30, 22, -14, 38, -42, 10, 30, -24]


def sfx_angle(m):
    """Where a placement sits in the headphones (degrees, - left / + right). Each sound gets its
    own spot; every reuse of it moves to the other side at a new angle so repeats don't sound
    pasted in. Beds (loops) stay nearer the middle. A manifest "angle" overrides."""
    if m.get("angle") is not None:
        return float(np.clip(m["angle"], -90, 90))
    import hashlib
    base = _ANGLES[int(hashlib.md5((m.get("role") or "").encode()).hexdigest()[:8], 16) % len(_ANGLES)]
    k = int(m.get("use", 0))
    if k:
        side = -np.sign(base) if k % 2 else np.sign(base)
        base = side * (30 + 15 * ((k - 1) % 3))
    return float(base * (0.6 if m.get("kind") == "loop" else 1.0))


def spatialize(seg, az):
    """Mono -> stereo (n, 2) for headphones at azimuth az: interaural time difference (Woodworth),
    level difference, and the head's shadow (far ear duller). Power is kept roughly constant;
    az = 0 is the plain mono signal on both sides."""
    seg = np.asarray(seg, np.float32)
    th = np.radians(np.clip(az, -90.0, 90.0))
    s = abs(np.sin(th))
    if s < 0.02:
        return np.stack([seg, seg], axis=1)
    from .dsp import butter, lfilter
    d = int(round(0.0875 / 343.0 * (abs(th) + s) * SR))            # up to ~0.66 ms
    fc = 18000.0 * (1 - s) + 2200.0 * s
    b, a = butter(2, min(fc, 0.45 * SR) / (SR / 2), btype="low")
    far = (1 - 0.65 * s) * seg + 0.65 * s * lfilter(b, a, seg).astype(np.float32)
    g_near, g_far = 10 ** (1.5 * s / 20), 10 ** (-7.0 * s / 20)
    norm = 1.0 / np.sqrt((g_near ** 2 + g_far ** 2) / 2)
    near = seg * (g_near * norm)
    far = np.concatenate([np.zeros(d, np.float32), far[: len(seg) - d]]) * (g_far * norm)
    L, R = (near, far) if az < 0 else (far, near)
    return np.stack([L, R], axis=1).astype(np.float32)


def build_sfx_bus(project, manifest, total_dur, log=None):
    """Clips are normalized to -18 dBFS active RMS; each placement's gain_db (from its
    role) sets its level relative to a voice at -20 LUFS. Stereo: each placement is put at
    its own angle in the headphones (sfx_angle)."""
    n = int(total_dur * SR) + SR
    bus = np.zeros((n, 2), np.float32)
    used = []
    cache_dir = os.path.join(project, "build", "cache", "sfx")
    for m in manifest:
        ch = m.get("sfx")
        if not ch:
            continue
        path = os.path.join(project, ch["file"])
        try:
            clip = _load_clip(path, m.get("rate", 1.0), cache_dir)
        except Exception as e:
            if log:
                log(f"  sfx load failed {path}: {e}")
            continue
        if len(clip) < 10:
            continue
        start = int(m["at"] * SR)
        if m["kind"] == "loop" and m.get("until"):
            body = _tame_bursts(_active_region(clip))
            off = int((m.get("use", 0) * 3.7 * SR) % max(1, len(body)))   # vary each hand-off
            body = np.concatenate([body[off:], body[:off]])
            seg = _fade(_loop_fill(body, max(int((m["until"] - m["at"]) * SR), int(0.5 * SR))),
                        0.8, m.get("fade_out", 1.2))
        else:
            L = int(m.get("maxlen", 5.0) * SR)
            if len(clip) > L:
                off = (m.get("use", 0) * L) % max(1, len(clip) - L)
                seg = clip[off: off + L].copy()
            else:
                seg = clip.copy()
            seg = _fade(seg, 0.02, 0.4)
        seg *= 10 ** (m.get("gain_db", -12) / 20)
        az = sfx_angle(m)
        e = min(start + len(seg), n)
        bus[start:e] += spatialize(seg, az)[: e - start]
        used.append(dict(m, angle=round(az, 1)))
    pk = np.abs(bus).max()
    if pk > 0.95:
        bus *= 0.95 / pk
    return bus, used


def _active_level(x, hop_s=0.05):
    """Median level (dB) of the speech frames in x."""
    db, _ = _frame_db(x, hop_s)
    if db is None or not len(db):
        return -60.0
    floor = np.percentile(db, 10)
    act = db[db > max(floor + 15, np.percentile(db, 40))]
    return float(np.median(act)) if len(act) else float(np.median(db))


def _recorded_signoff(project, duration, phrase=("you've", "been", "listening")):
    """A sign-off already spoken near the end of the recording: (out_t0, out_t1) or None."""
    p = os.path.join(project, "build", "transcript.json")
    if not os.path.exists(p):
        return None
    words = [w for w in json.load(open(p))["words"] if not w["cut"]]
    norm = lambda s: s.lower().replace("\u2019", "'").strip(".,!?\"' ")
    for i in range(len(words) - len(phrase), -1, -1):
        if words[i]["t0"] < duration - 150:
            break
        if all(norm(words[i + k]["text"]) == phrase[k] for k in range(len(phrase))):
            j = i
            while j + 1 < len(words) and words[j + 1]["t0"] - words[j]["t1"] < 1.5:
                j += 1
            return words[i]["t0"], words[j]["t1"]
    return None


def _place_outro(v, project, prof, ops, analysis, log):
    """Overdub the profile's outro, level-matched to the voice. Where it goes:
    default -- replace a sign-off already spoken at the end of the recording (it fades out and
    the clip comes in at the same spot), else 1.2 s after the last speech;
    {"op":"outro","at":"end"} -- after the last speech, leaving any recorded sign-off;
    {"op":"outro","sid","t"} -- at that point of the recording; {"op":"outro","at":"off"} -- none."""
    from . import edits as _edits, fx as _fx
    if not prof or not prof.get("outro"):
        return v, None
    op = (_edits.of(ops, "outro") or [None])[-1]
    if op and op.get("at") == "off":
        return v, None
    from . import profile as _profile
    clip, sr = sf.read(os.path.join(_profile.PROFILES, prof["outro"]["file"]), dtype="float32")
    if clip.ndim > 1:
        clip = clip.mean(1)
    clip = clip * 10 ** ((_active_level(v) - _active_level(clip)) / 20)
    at, replaced = None, None
    if op is None:
        replaced = _recorded_signoff(project, len(v) / SR)
        if replaced:
            a, b = int((replaced[0] - 0.12) * SR), min(len(v), int((replaced[1] + 0.35) * SR))
            nf = int(0.06 * SR)
            v[a: a + nf] *= np.linspace(1, 0, nf, dtype=np.float32)
            v[a + nf: b] = 0.0
            if b < len(v):
                v[b: b + nf] *= np.linspace(0, 1, min(nf, len(v) - b), dtype=np.float32)
            at = replaced[0] - 0.05
    if op and op.get("sid"):
        sid_index = {s["sid"]: i for i, s in enumerate(list_sessions(project))}
        si = sid_index.get(op["sid"])
        if si is not None:
            r = _fx.src_to_out(analysis, si, op["t"] - 0.01, op["t"] + 0.01)
            at = r[0][0] if r else None
    if at is None:
        db, _ = _frame_db(v, 0.05)
        db = db if db is not None else np.zeros(0)
        floor = np.percentile(db, 10) if len(db) else -90
        voiced = np.where(db > floor + 15)[0]
        last = (voiced[-1] + 1) * 0.05 if len(voiced) else len(v) / SR
        at = last + 1.2
    a = int(at * SR)
    need = a + len(clip) + int(1.0 * SR)
    if need > len(v):
        v = np.pad(v, (0, need - len(v)))
    v[a:a + len(clip)] += clip
    if log:
        log(f"outro overdub at {at:.2f} s ({len(clip) / SR:.1f} s)"
            + (f", replacing the sign-off recorded at {replaced[0]:.2f}-{replaced[1]:.2f} s" if replaced else ""))
    return v, {"at": round(at, 3), "dur": round(len(clip) / SR, 3),
               "replaced": [round(replaced[0], 3), round(replaced[1], 3)] if replaced else None}


def _project_meta(project):
    mp = os.path.join(project, "project.json")
    return json.load(open(mp)) if os.path.exists(mp) else {}


def _project_profile(project):
    from . import profile as _profile
    return _profile.load(_project_meta(project).get("profile"))


def build_final(project, analysis, sfx_manifest=None, out_name="master", fmt="mp3",
                target_I=-16.0, target_TP=-1.5, duck=True, log=None):
    from . import edits as _edits, fx as _fx, profile as _profile
    log = log or (lambda *a: None)
    build = os.path.join(project, "build")
    os.makedirs(build, exist_ok=True)
    progress.stage("Mixing & mastering", "editing the voice track")
    voice, _ = assemble_voice(project, analysis)
    raw = os.path.join(build, "voice_raw.wav")
    sf.write(raw, voice, SR, subtype="PCM_24")
    out = os.path.join(build, f"{out_name}.{fmt}")
    prof = _project_profile(project)
    ops = _edits.load(project)
    info = {"profile": prof["name"] if prof else None,
            "profile_amount": _project_meta(project).get("profile_amount", 1.0), "effects": [], "outro": None}
    dur = len(voice) / SR

    with tempfile.TemporaryDirectory() as td:
        voc0, voc = os.path.join(td, "voc0.wav"), os.path.join(td, "voc.wav")
        chain = VOICE_CHAIN
        if prof and (prof.get("mic") or prof.get("voice")):
            progress.report(0.03, f"measuring the mic against '{prof['name']}'")
            st, info["mic"] = _profile.chain_settings(voice, prof, log=log)
            chain = voice_chain(**st)
            info["chain"] = st
        progress.report(0.05, "cleaning up the voice")
        ffmpeg(["-i", raw, "-af", chain, "-ar", str(SR), "-ac", "1", "-c:a", "pcm_s24le", voc0], log,
               on_progress=progress.sub(0.05, 0.22), total=dur)
        progress.report(0.22, "setting the voice level")
        normalize_to(voc0, voc, -20.0, -3.0)          # reference level for the SFX balance
        v, _ = sf.read(voc, dtype="float32")
        if prof:
            progress.report(0.26, f"matching mic profile '{prof['name']}'")
            v, info["eq"] = _profile.eq_match(v, prof, amount=_project_meta(project).get("profile_amount", 1.0), log=log)
        fx_ranges = []
        sid_index = {s["sid"]: i for i, s in enumerate(list_sessions(project))}
        for o in _edits.of(ops, "fx"):
            si = sid_index.get(o.get("sid"))
            if si is not None:
                fx_ranges += [(a, b, o["fx"]) for a, b in _fx.src_to_out(analysis, si, o["t0"], o["t1"])]
        if fx_ranges:
            progress.report(0.3, "applying effects")
            v = _fx.apply(v, fx_ranges, log=log)
            info["effects"] = [[round(a, 3), round(b, 3), n] for a, b, n in fx_ranges]
        if prof and info.get("mic") and _profile.praat_voice is not None:
            after = _profile.praat_voice(v, SR, max_seconds=120.0)
            if after:
                info["mic"]["processed_voice"] = after
                rel, raw_v = prof.get("voice") or {}, info["mic"]["raw"]["voice"]
                def fm(k):
                    vals = [d.get(k) for d in (raw_v, after, rel)]
                    return "/".join("-" if v is None else f"{v:.1f}" for v in vals)
                log(f"  voice quality raw/processed/release: HNR {fm('hnr_db')} dB, CPPS {fm('cpps_db')} dB")
        v, info["outro"] = _place_outro(v, project, prof, ops, analysis, log)
        sf.write(voc, v, SR, subtype="PCM_24")
        if prof or fx_ranges or info["outro"]:
            normalize_to(voc, voc0, -20.0, -3.0)      # back to the reference level after EQ/fx
            voc, voc0 = voc0, voc
        dur = len(v) / SR
        premix = voc
        if sfx_manifest and any(m.get("sfx") for m in sfx_manifest):
            progress.report(0.34, "laying in the sound effects")
            bus, used = build_sfx_bus(project, sfx_manifest, dur, log=log)
            busp = os.path.join(td, "bus.wav")
            sf.write(busp, bus[: len(v)] if len(bus) > len(v) else np.pad(bus, ((0, len(v) - len(bus)), (0, 0))),
                     SR, subtype="PCM_24")
            info["sfx_angles"] = [[round(u["at"], 2), u.get("role"), u["angle"]] for u in used]
            log(f"sfx bus: {len(used)} placements over {dur:.1f}s")
            premix = os.path.join(td, "premix.wav")
            # the voice sits in the middle; the effects bus is stereo
            if duck:
                fg = ("[0:a]asplit=2[v][sc];[v]pan=stereo|c0=c0|c1=c0[vs];"
                      "[1:a][sc]sidechaincompress=threshold=0.03:ratio=6:attack=15:release=320:makeup=1[duck];"
                      "[vs][duck]amix=inputs=2:normalize=0:dropout_transition=0[mix]")
            else:
                fg = "[0:a]pan=stereo|c0=c0|c1=c0[vs];[vs][1:a]amix=inputs=2:normalize=0[mix]"
            progress.report(0.4, "mixing voice + effects")
            ffmpeg(["-i", voc, "-i", busp, "-filter_complex", fg, "-map", "[mix]",
                    "-ar", str(SR), "-ac", "2", "-c:a", "pcm_s24le", premix], log,
                   on_progress=progress.sub(0.4, 0.55), total=dur)
        # keep the un-mastered mix (lossless) so exports in any format are mastered from it
        ffmpeg(["-i", premix, "-c:a", "flac", "-sample_fmt", "s32", os.path.join(build, "premix.flac")], log)
        mv = normalize_to(premix, out, target_I, target_TP, log, on_progress=progress.sub(0.55, 1.0))
        info["master"] = {k: mv.get(k) for k in ("I", "TP", "LRA", "gain_db", "ceiling_db")}
    info["duration"] = round(dur, 3)
    info["ops"] = ops
    json.dump(info, open(os.path.join(build, "render.json"), "w"), indent=1)
    log(f"wrote {out}")
    return out


def script_info(project):
    """What the import saved about the script: its full title (with tags), its writer and URL."""
    import html as _html
    p = os.path.join(project, "source.html")
    out = {"full_title": None, "writer": None, "url": None, "work": None}
    mp = os.path.join(project, "project.json")
    if os.path.exists(mp):
        meta = json.load(open(mp))
        out["url"] = meta.get("source")
        if meta.get("kind") == "podfic":            # a fic from AO3: the import kept its details
            from . import ao3
            w = meta["work"]
            return {"full_title": ao3.full_title(w), "writer": ao3.writer(w) or None, "url": w["url"], "work": w}
    if os.path.exists(p):
        m = _re.search(r"<title>(.*?)</title>", open(p, encoding="utf-8", errors="replace").read(), _re.S)
        if m:
            t = _re.sub(r"\s*-\s*scriptbin\s*$", "", _html.unescape(m.group(1)).strip())
            a = _re.match(r"^([^:\[\s]{1,40}):\s*(.*)$", t, _re.S)       # "writer: title"
            if a:
                out["writer"], t = a.group(1), a.group(2)
            out["full_title"] = _re.sub(r"\s+", " ", t).strip()
    return out


def export_title(project):
    """A filename-friendly title for the release: the script's title without its writer, tags
    and emoji, else the project name."""
    t = script_info(project)["full_title"]
    if t:
        t = _re.sub(r"\[[^\]]*\]", "", t)                           # [tags]
        t = "".join(ch for ch in t if ch.isalnum() or ch in " '’,.!?&-()").strip(" -.,")
        t = _re.sub(r"\s+", " ", t)
    return t or os.path.basename(os.path.abspath(project))


def export_tags(project, artist=None, genre=None):
    """Tags for an exported release: title, artist (the performer), composer (the script's
    writer), a comment crediting the script with its link, genre, year, encoder."""
    si = script_info(project)
    genre = genre if genre is not None else "Podfic" if si["work"] else "Audio Roleplay"
    tags = {"title": export_title(project)}
    if artist:
        tags["artist"] = artist
    if si["writer"]:
        tags["composer"] = si["writer"]
    credit = []
    if si["full_title"]:
        credit.append(f"{'Podfic of' if si['work'] else 'Script:'} \u201c{si['full_title']}\u201d")
    if si["writer"]:
        credit.append(f"by {si['writer']}")
    if si["url"]:
        credit.append(f"\u2014 {si['url']}")
    if credit:
        tags["comment"] = " ".join(credit)
    if genre:
        tags["genre"] = genre
    tags["date"] = time.strftime("%Y")
    tags["encoded_by"] = "voice-booth"
    return tags


def export_master(project, dest, target_I=-16.0, target_TP=-1.5, artist=None, genre=None, log=None):
    """Master the saved mix (build/premix.flac) straight into dest's format (.mp3 V0, .m4a AAC
    256k, .wav 24-bit, .flac), verified to the same loudness and true-peak targets."""
    src = os.path.join(project, "build", "premix.flac")
    if not os.path.exists(src):
        raise FileNotFoundError("no saved mix yet: run Build & Master (booth render) first")
    progress.stage("Exporting", os.path.basename(dest))
    tmp = dest + ".part" + os.path.splitext(dest)[1]
    v = normalize_to(src, tmp, target_I, target_TP, log, on_progress=progress.report, hq=True,
                     meta=export_tags(project, artist, genre))
    os.replace(tmp, dest)
    if log:
        log(f"exported {dest}  ({v['I']} LUFS, {v['TP']} dBTP)")
    return dest


def export_range(project, dest, start, end, artist=None, genre=None, log=None):
    """Export part of the master (start..end s): the saved mix with exactly the master's gain and
    limiter, so it sounds as it does in the full release (not re-normalized on its own)."""
    src = os.path.join(project, "build", "premix.flac")
    rj = os.path.join(project, "build", "render.json")
    mst = json.load(open(rj)).get("master") if os.path.exists(rj) else None
    if not os.path.exists(src):
        raise FileNotFoundError("no saved mix yet: run Build & Master first")
    if not mst or mst.get("gain_db") is None:
        # a mix rendered before the master's gain was recorded: work it out from the mix
        m = measure(src)
        mst = {"gain_db": -16.0 - m["I"], "ceiling_db": -2.3}
    progress.stage("Exporting", f"{os.path.basename(dest)} ({end - start:.1f} s)")
    fade = min(0.05, (end - start) / 4)
    af = (f"volume={mst['gain_db']:.3f}dB,aresample={SR*4},"
          f"alimiter=limit={10 ** (mst['ceiling_db'] / 20):.5f}:attack=5:release=60:asc=1:level=false,"
          f"aresample={SR},afade=t=in:d={fade:.3f},afade=t=out:st={max(0.0, end - start - fade):.3f}:d={fade:.3f}")
    tags = export_tags(project, artist, genre)
    tags["title"] = f"{tags['title']} (excerpt)"
    targs = [a for k, v in tags.items() for a in ("-metadata", f"{k}={v}")]
    if _ext(dest) == "mp3":
        targs += ["-id3v2_version", "3", "-write_id3v1", "1"]
    ffmpeg(["-ss", f"{start:.3f}", "-to", f"{end:.3f}", "-i", src, "-af", af, "-ar", str(SR)]
           + _codec(_ext(dest), True) + targs + [dest], log, on_progress=progress.report, total=end - start)
    if log:
        log(f"exported {dest}  ({end - start:.1f} s from {start:.2f} s)")
    return dest


def sfx_preview(project, manifest, log=None):
    """Render just the SFX bus (as it would sit under a -20 LUFS voice) to listen to
    the layout. Brought up to -20 LUFS for audibility, true-peak limited. None if no
    placement has a clip (nothing to hear)."""
    ends = [(m.get("until") or (m["at"] + m.get("maxlen", 5))) for m in manifest if m.get("sfx")]
    if not ends:
        return None
    dur = max(ends) + 2.0
    bus, used = build_sfx_bus(project, manifest, dur, log=log)
    with tempfile.TemporaryDirectory() as td:
        raw = os.path.join(td, "bus.wav")
        sf.write(raw, bus, SR, subtype="PCM_24")
        out = os.path.join(project, "build", "sfx_preview.mp3")
        normalize_to(raw, out, -20.0, -1.5, log)
    return out
