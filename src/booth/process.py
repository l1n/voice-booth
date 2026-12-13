"""Analysis pipeline: recorded sessions -> edit decision list + SFX anchor times."""
import glob, json, os, time
import numpy as np
import soundfile as sf

from . import asr, claps, edits, progress, script
from .align import (BACK, BACK_CLAP, BACK_WEAK, FWD, align, build_runs, piece_times,
                    resolve, run_extents)


def log_print(msg):
    print(time.strftime("%H:%M:%S"), msg, flush=True)


def list_sessions(project):
    out = []
    for d in sorted(glob.glob(os.path.join(project, "sessions", "*"))):
        meta_p = os.path.join(d, "session.json")
        # audio.flac (terminal booth) or audio.caf / audio.wav (Booth.app)
        audio_p = next((os.path.join(d, f) for f in ("audio.flac", "audio.caf", "audio.wav")
                        if os.path.exists(os.path.join(d, f))), None)
        if os.path.exists(meta_p) and audio_p:
            meta = json.load(open(meta_p))
            meta["dir"], meta["audio"] = d, audio_p
            meta["sid"] = os.path.basename(d)
            out.append(meta)
    return out


def load_audio(path):
    x, sr = sf.read(path, dtype="float32", always_2d=True)
    return x.mean(1), sr


def cached_asr(project, sess, x, sr, model, log, on_progress=None):
    st = os.stat(sess["audio"])
    key = f"{sess['sid']}_{model}_{int(st.st_mtime)}_{st.st_size}"
    cp = os.path.join(project, "build", "cache", f"asr_{key}.json")
    if os.path.exists(cp):
        if on_progress:
            on_progress(1.0)
        return json.load(open(cp))
    words = asr.transcribe(x, sr, model=model, log=log, on_progress=on_progress)
    os.makedirs(os.path.dirname(cp), exist_ok=True)
    json.dump(words, open(cp, "w"))
    return words


def _mmss(t):
    return f"{int(t) // 60}:{int(t) % 60:02d}"


def voiced_frames(x, sr, t0, t1, floor_db, above=15.0, frame=0.05):
    """(frame start times, voiced mask) for [t0, t1]: frames more than `above` dB over the floor."""
    hop = int(frame * sr)
    i0, i1 = max(0, int(t0 * sr)), min(len(x), int(t1 * sr))
    n = max(0, (i1 - i0) // hop)
    if n == 0:
        return np.zeros(0), np.zeros(0, bool)
    db = 10 * np.log10((x[i0: i0 + n * hop].reshape(n, hop) ** 2).mean(1) + 1e-12)
    return t0 + np.arange(n) * frame, db > floor_db + above


def extend_unheard_starts(pieces, runs, audio, floors, per_word=0.7, max_gap=2.5, log=log_print):
    """Whispered or hushed openings often aren't recognized at all, so a piece would start at the
    first word the recognizer did catch and drop what came before it. Where the script words before
    a piece aren't covered by any take, pull its start back over the voiced audio that precedes
    its first word (within its own take, at most ~0.7 s per missing word, stopping at a 2.5 s
    silence or an earlier piece)."""
    for n, p in enumerate(pieces):
        if p.get("outro"):
            continue
        prev = pieces[n - 1] if n else None
        missing = p["lo"] - (prev["hi"] + 1 if prev else 0)
        if missing <= 0:
            continue
        x, sr = audio[p["session"]]
        r = runs[p["run"]]
        lo = r["t_lo"]
        if prev and prev["session"] == p["session"] and prev["t1"] <= p["w_first"]:
            lo = max(lo, prev["t1"])
        lo = max(lo, p["w_first"] - (1.0 + per_word * missing))
        ts, voiced = voiced_frames(x, sr, lo, p["w_first"], floors[p["session"]])
        onset, last_voiced = None, p["w_first"]
        for t, v in zip(ts[::-1], voiced[::-1]):
            if v:
                if last_voiced - t > max_gap:
                    break
                onset, last_voiced = t, t
        if onset is not None and onset - 0.3 < p["t0"]:
            new_t0 = max(lo, onset - 0.3)
            if p["t0"] - new_t0 > 0.1:
                log(f"take {p['run']}: {missing} unrecognized script word(s) before it -> starting "
                    f"{p['t0'] - new_t0:.1f} s earlier ({new_t0:.2f} s) to keep the voice there")
                p["t0"] = new_t0
    return pieces


def silence_map(x, sr, t0, t1, cap, floor_db, frame=0.02):
    """Return keep-ranges inside [t0, t1], shortening silences longer than `cap` to `cap`."""
    if cap <= 0:
        return [(t0, t1)]
    i0, i1 = int(t0 * sr), int(t1 * sr)
    seg = x[i0:i1]
    hop = int(frame * sr)
    n = len(seg) // hop
    if n < 3:
        return [(t0, t1)]
    db = 10 * np.log10((seg[: n * hop].reshape(n, hop) ** 2).mean(1) + 1e-12)
    quiet = db < floor_db
    keep, start, j = [], t0, 0
    while j < n:
        if not quiet[j]:
            j += 1
            continue
        k = j
        while k < n and quiet[k]:
            k += 1
        dur = (k - j) * frame
        if dur > cap:
            a = t0 + j * frame + cap / 2
            b = t0 + k * frame - cap / 2
            keep.append((start, a))
            start = b
        j = k
    keep.append((start, t1))
    return [(a, b) for a, b in keep if b - a > 0.01]


# SFX planning ---------------------------------------------------------------
from .sfxroles import ROLES, STOP_RE, is_overlay, roles_for


def plan_sfx(items, words, wt, duration):
    """Timed SFX placements. Each cue -> one or more role layers at its anchor time.
    Loops run until the next cue or a stop marker (e.g. "catching breath", "sfx ends"; see
    sfxroles.py); any new cue ends running loops (it restates the scene), except one that only
    plays incidental sounds (overlay roles: a phone buzzing, a zipper)."""
    by_item = {}
    for gi, w in enumerate(words):
        by_item.setdefault(w["item"], []).append((w["i"], gi))

    def t_of(gi, edge):
        if gi is None or gi >= len(wt) or wt[gi] is None:
            return None
        return wt[gi][0] if edge == "t0" else wt[gi][1]

    def prev_end(pos):
        for b in range(pos - 1, -1, -1):
            if items[b]["kind"] == "say" and items[b]["id"] in by_item:
                return t_of(by_item[items[b]["id"]][-1][1], "t1")
        return None

    def next_start(pos):
        for f in range(pos + 1, len(items)):
            if items[f]["kind"] == "say" and items[f]["id"] in by_item:
                return t_of(by_item[items[f]["id"]][0][1], "t0")
        return None

    events = []   # (at, kind, payload)
    for pos, it in enumerate(items):
        if it["kind"] == "sfx":
            pt, nt = prev_end(pos), next_start(pos)
            if pt is None and nt is None:
                continue
            at = 0.3 if pt is None else (pt + 0.3 if nt is None else pt + min(0.4, (nt - pt) * 0.35))
            ctx = it["raw"].strip("[] ")
            for c in it["cues"]:
                kind = "stop" if STOP_RE.search(c) else "cue"
                events.append((at, kind, {"item": it["id"], "pos": pos, "text": c, "context": ctx}))
            if not it["cues"]:
                txt = " ".join(it.get("nonverbals", [])) + " " + it.get("scene", "")
                if STOP_RE.search(txt):
                    events.append((at, "stop", {"item": it["id"], "pos": pos, "text": txt.strip()}))
        elif it["kind"] == "say" and it.get("inline") and it["id"] in by_item:
            toks = by_item[it["id"]]
            for inl in it["inline"]:
                ctx = "; ".join(inl.get("cues", []) + inl.get("nonverbals", []) + [inl.get("scene", "")])
                for c in inl.get("cues", []):
                    gi = next((g for (i, g) in toks if i >= inl["at_word"]), toks[-1][1])
                    at = t_of(gi, "t0")
                    if at is not None:
                        kind = "stop" if STOP_RE.search(c) else "cue"
                        events.append((max(0.0, at - 0.05), kind,
                                       {"item": it["id"], "pos": pos, "text": c, "context": ctx}))
    events.sort(key=lambda e: e[0])
    layers = [roles_for(ev["text"], ev.get("context", "")) if kind == "cue" else [] for _, kind, ev in events]
    # what ends a running loop: a stop marker, or a cue that isn't only incidental sounds
    ends = [kind == "stop" or not ls or not all(is_overlay(r) for r, _ in ls)
            for (_, kind, _), ls in zip(events, layers)]

    plan, use_count = [], {}
    for n, (at, kind, ev) in enumerate(events):
        if kind != "cue":
            continue
        stop_next = next((e for e, end in zip(events[n + 1:], ends[n + 1:]) if end and e[0] > at + 0.2), None)
        nxt = stop_next[0] if stop_next else None
        for role, rate in layers[n]:
            spec = ROLES[role]
            pl = {"id": len(plan), "item": ev["item"], "pos": ev["pos"], "text": ev["text"],
                  "role": role, "kind": spec["kind"], "rate": rate, "gain_db": spec["gain"],
                  "at": round(at, 3), "until": None, "use": use_count.get(role, 0)}
            use_count[role] = pl["use"] + 1
            if spec["kind"] == "loop":
                end = nxt if nxt is not None else min(at + 60.0, duration)
                pl["until"] = round(max(at + 2.0, min(end, at + 120.0, duration)), 3)
                pl["fade_out"] = 3.0 if (stop_next and stop_next[1] == "stop") else 1.2
            else:
                pl["maxlen"] = spec["maxlen"]
            plan.append(pl)
    return plan


def analyze(project, model="small.en", silence_cap=3.0, overrides=None, lead_in=4.0, log=log_print):
    items, words = script.load(os.path.join(project, "script.md"))
    N = len(words)
    sessions = list_sessions(project)
    if not sessions:
        raise SystemExit("no recorded sessions yet")
    audio, asr_all, bounds, events = [], [], [], {}
    sess_info = []
    progress.stage("Transcribing")
    import soundfile as _sf
    durs = []
    for s_ in sessions:
        try:
            durs.append(_sf.info(s_["audio"]).duration)
        except Exception:
            durs.append(1.0)
    for si, sess in enumerate(sessions):
        done_before, total_d = sum(durs[:si]), max(1e-6, sum(durs))
        detail = f"session {si + 1} of {len(sessions)}" if len(sessions) > 1 else ""
        progress.report(done_before / total_d, (detail + " · loading audio").strip(" ·"))
        x, sr = load_audio(sess["audio"])
        audio.append((x, sr))
        dur = len(x) / sr
        on_p = lambda f, a=done_before, d=durs[si]: progress.report(
            (a + f * d) / total_d, (detail + f" · {_mmss(f * d)} of {_mmss(d)}").strip(" ·"))
        ws = cached_asr(project, sess, x, sr, model, log, on_progress=on_p)
        cl = claps.detect(x, sr, ref_loud_db=sess.get("clap_ref_db"))
        # room-tone segment is not part of the performance
        rt = sess.get("roomtone")
        s_lo = rt[1] + 0.1 if rt and rt[0] < 1.0 else 0.0
        ws = [w for w in ws if w["t0"] >= s_lo]
        for w in ws:
            w["session"] = si
        k0 = len(asr_all)
        asr_all.extend(ws)
        bounds.append((s_lo, dur))
        # place boundary events before the first ASR word that starts after them
        evs = [dict(c, kind="clap") for c in cl] + \
              [{"kind": "marker", "t": m, "t0": m, "t1": m} for m in sess.get("markers", [])]
        for e in evs:
            for kk in range(k0, len(asr_all)):
                if asr_all[kk]["t0"] >= e["t"] - 0.05:
                    prev = events.get(kk)
                    # keep the strongest event per gap (marker > strong clap > weak clap)
                    rank = lambda v: 3 if v["kind"] == "marker" else (2 if v.get("strength") == "strong" else 1)
                    if prev is None or rank(e) > rank(prev):
                        events[kk] = e
                    break
        if len(asr_all) > k0:
            events[k0] = {"kind": "session", "t": s_lo, "t0": s_lo, "t1": s_lo}
        sess_info.append({"sid": sess["sid"], "dur": round(dur, 2), "words": len(ws),
                          "claps": cl, "markers": sess.get("markers", [])})
        log(f"session {sess['sid']}: {dur:.1f}s, {len(ws)} words, "
            f"{sum(c['strength']=='strong' for c in cl)} strong / {sum(c['strength']=='weak' for c in cl)} weak claps")
    progress.stage("Aligning takes")
    M = len(asr_all)
    back = np.full(M, BACK)
    fwd = np.full(M, FWD)
    for k, e in events.items():
        if e["kind"] == "session":
            back[k], fwd[k] = BACK_CLAP, 0.5
        elif e["kind"] == "marker" or e.get("strength") == "strong":
            back[k] = BACK_CLAP
        else:
            back[k] = BACK_WEAK
    path = align(asr_all, words, back, fwd)
    progress.report(0.6)
    runs = build_runs(asr_all, path, events)
    run_extents(runs, bounds)
    owner, pieces = resolve(runs, N, overrides)
    pieces = piece_times(runs, pieces, N)
    floors = {si: float(np.percentile(10 * np.log10(
        (x[: len(x) // 2400 * 2400].reshape(-1, 2400) ** 2).mean(1) + 1e-12), 10)) for si, (x, sr) in enumerate(audio)}
    pieces = extend_unheard_starts(pieces, runs, audio, floors, log=log)

    # claps to cut: those that opened a retake, plus unmistakable ones wherever they are
    # (e.g. a clap before an outro, with no words after it to open a take)
    confirmed_claps = [dict(r["event"], session=r["session"]) for r in runs
                       if r["opened_by"] == "clap" and r["event"] and r["event"].get("kind") == "clap"]
    for si_, s_ in enumerate(sess_info):
        for c in s_["claps"]:
            if c.get("certain") and not any(e["session"] == si_ and abs(e["t"] - c["t"]) < 0.05 for e in confirmed_claps):
                confirmed_claps.append(dict(c, kind="clap", session=si_))
    for si_, s_ in enumerate(sess_info):
        s_["claps_used"] = sum(1 for e in confirmed_claps if e["session"] == si_)

    # trailing un-anchored takes after the final take (e.g. a clapped-in breathing outro)
    if pieces and pieces[-1]["hi"] >= N - 1:
        last_run = pieces[-1]["run"]
        for r in runs[last_run + 1:]:
            if r["anchored"]:
                break
            pieces.append({"run": r["id"], "lo": N - 1, "hi": N - 1, "session": r["session"],
                           "t0": r["t_lo"], "t1": r["t_hi"], "outro": True,
                           "w_first": r["words"][0]["t0"], "w_last": r["words"][-1]["t1"]})

    # user edits (review editor): cuts remove source audio from the pieces
    ops = edits.load(project)
    sid_index = {s["sid"]: i for i, s in enumerate(sessions)}
    user_cuts = edits.by_session(ops, "cut", sid_index)
    cut_marks = []                                   # (session, src0, src1, out position)

    # EDL with long silences shortened
    first_say = next((i for i, it in enumerate(items) if it["kind"] == "say"), 0)
    opens_with_sfx = any(it["kind"] == "sfx" and it["cues"] for it in items[:first_say])
    edl, out_t = [], 0.0
    if opens_with_sfx and lead_in > 0 and pieces:
        edl.append({"piece": -1, "session": pieces[0]["session"], "roomtone": True,
                    "src_t0": 0.0, "src_t1": lead_in, "out_t0": 0.0})
        out_t = lead_in
    for pi, p in enumerate(pieces):
        x, sr = audio[p["session"]]
        floor = np.percentile(10 * np.log10(
            (x[: len(x) // 960 * 960].reshape(-1, 960) ** 2).mean(1) + 1e-12), 10) + 8.0
        # cut only claps that actually opened a retake (unconfirmed "claps" stay: they weren't)
        cuts = sorted((e["t0"], e["t1"]) for e in confirmed_claps
                      if e["session"] == p["session"] and e["t1"] > p["t0"] and e["t0"] < p["t1"])
        spans, cur0 = [], p["t0"]
        for c0, c1 in cuts:
            if c0 > cur0:
                spans.append((cur0, c0))
            cur0 = max(cur0, c1)
        spans.append((cur0, p["t1"]))
        keep = [kb for sa, sb in spans if sb - sa > 0.02
                for kb in silence_map(x, sr, sa, sb, silence_cap, floor)]
        for kind, a, b in edits.subtract(keep, user_cuts.get(p["session"], [])):
            if kind == "cut":
                cut_marks.append((p["session"], a, b, round(out_t, 4)))
                continue
            edl.append({"piece": pi, "session": p["session"], "src_t0": round(a, 4),
                        "src_t1": round(b, 4), "out_t0": round(out_t, 4)})
            out_t += b - a
    total = out_t

    def to_out(session, t):
        for e in edl:
            if e.get("roomtone"):
                continue
            if e["session"] == session and e["src_t0"] - 1e-6 <= t <= e["src_t1"] + 1e-6:
                return e["out_t0"] + (t - e["src_t0"])
        # inside a removed silence: snap to the nearest join
        best = min((e for e in edl if e["session"] == session and not e.get("roomtone")),
                   key=lambda e: min(abs(t - e["src_t0"]), abs(t - e["src_t1"])), default=None)
        if best is None:
            return None
        return best["out_t0"] if abs(t - best["src_t0"]) < abs(t - best["src_t1"]) else \
            best["out_t0"] + best["src_t1"] - best["src_t0"]

    # script word -> output time, from the owning take
    wt = [None] * N
    for r in runs:
        for x in r["words"]:
            j = x["idx"]
            if j is not None and owner[j] == r["id"]:
                a, b = to_out(r["session"], x["t0"]), to_out(r["session"], x["t1"])
                if a is not None:
                    wt[j] = [round(a, 3), round(b, 3)]
    # interpolate unaligned-but-owned positions
    known = [j for j in range(N) if wt[j]]
    for j in range(N):
        if wt[j] is None and owner[j] >= 0 and known:
            lo = max((k for k in known if k < j), default=None)
            hi = min((k for k in known if k > j), default=None)
            if lo is not None and hi is not None:
                f = (j - lo) / (hi - lo)
                t = wt[lo][1] + f * (wt[hi][0] - wt[lo][1])
                wt[j] = [round(t, 3), round(t + 0.2, 3)]

    # per-line status for the review UI
    lines = []
    for it in items:
        if it["kind"] != "say" or it["w1"] <= it["w0"]:
            continue
        span = range(it["w0"], it["w1"])
        own = [int(owner[j]) for j in span]
        takes = sorted({r["id"] for r in runs if r["lo"] is not None and r["anchored"]
                        and r["lo"] <= it["w1"] - 1 and r["hi"] >= it["w0"]})
        miss = sum(o < 0 for o in own)
        lines.append({"item": it["id"], "takes": takes,
                      "chosen": max(set(own), key=own.count) if own else -1,
                      "missing_words": miss,
                      "t": wt[it["w0"]][0] if wt[it["w0"]] else None})

    sfx_plan = plan_sfx(items, words, wt, total)

    runs_out = [{k: r[k] for k in ("id", "session", "opened_by", "lo", "hi", "good", "anchored",
                                   "t_lo", "t_hi")} | {"n_words": len(r["words"]),
                                   "text": " ".join(x["text"] for x in r["words"])[:400]}
                for r in runs]
    result = {"created": time.strftime("%Y-%m-%d %H:%M:%S"), "model": model,
              "sessions": sess_info, "runs": runs_out, "pieces": pieces, "edl": edl,
              "duration": round(total, 3), "word_times": wt, "lines": lines, "sfx_plan": sfx_plan,
              "n_script_words": N, "recorded_words": int((owner >= 0).sum())}
    os.makedirs(os.path.join(project, "build"), exist_ok=True)
    json.dump(result, open(os.path.join(project, "build", "analysis.json"), "w"), indent=1)
    write_transcript(project, sessions, items, asr_all, path, edl, cut_marks, sfx_plan, total, audio)
    progress.report(1.0)
    log(f"{len(runs)} takes -> {len(pieces)} pieces, {len(edl)} edits, "
        f"{result['recorded_words']}/{N} script words covered, {total:.1f}s")
    return result


def write_transcript(project, sessions, items, asr_all, path, edl, cut_marks, sfx_plan, total, audio):
    """Words of the finished master, in master time, for the review editor (build/transcript.json).
    Words removed by the user's cuts stay in, flagged, at the point where they were cut."""
    item_of = {}
    for it in items:
        if it["kind"] == "say":
            for j in range(it["w0"], it["w1"]):
                item_of[j] = it["id"]
    idx_of = {rec["k"]: rec["idx"] for rec in path}
    by_sess = {}
    for e in edl:
        if not e.get("roomtone"):
            by_sess.setdefault(e["session"], []).append(e)
    words = []
    for k, w in enumerate(asr_all):
        si, mid = w["session"], 0.5 * (w["t0"] + w["t1"])
        e = next((e for e in by_sess.get(si, []) if e["src_t0"] - 0.03 <= mid <= e["src_t1"] + 0.03), None)
        if e is not None:
            t0 = e["out_t0"] + max(0.0, w["t0"] - e["src_t0"])
            t1 = e["out_t0"] + min(e["src_t1"], w["t1"]) - e["src_t0"]
            cut = False
        else:
            c = next((c for c in cut_marks if c[0] == si and c[1] - 0.03 <= mid <= c[2] + 0.03), None)
            if c is None:
                continue                                     # an unused take
            t0 = t1 = c[3]
            cut = True
        j = idx_of.get(k)
        words.append({"k": k, "text": w["text"], "t0": round(t0, 3), "t1": round(max(t0, t1), 3),
                      "sid": sessions[si]["sid"], "s0": round(w["t0"], 3), "s1": round(w["t1"], 3),
                      "item": item_of.get(j) if j is not None else None, "cut": cut})
    # speech the recognizer didn't catch (whispers, hushed openings): show it as "(…)" so it can be
    # seen, played and cut like any word
    floors = {}
    pk = -1
    for e in edl:
        if e.get("roomtone"):
            continue
        si = e["session"]
        x, sr = audio[si]
        if si not in floors:
            floors[si] = float(np.percentile(10 * np.log10(
                (x[: len(x) // 2400 * 2400].reshape(-1, 2400) ** 2).mean(1) + 1e-12), 10))
        heard = [(w["t0"] - 0.2, w["t1"] + 0.2) for w in asr_all if w["session"] == si
                 and w["t1"] > e["src_t0"] and w["t0"] < e["src_t1"]]
        ts, voiced = voiced_frames(x, sr, e["src_t0"], e["src_t1"], floors[si])
        segs, a = [], None
        for t, v in zip(ts, voiced):
            v = v and not any(h0 <= t + 0.025 <= h1 for h0, h1 in heard)
            if v and a is None:
                a = t
            if not v and a is not None:
                segs.append((a, t)); a = None
        if a is not None:
            segs.append((a, ts[-1] + 0.05))
        merged = []
        for s0, s1 in segs:
            if merged and s0 - merged[-1][1] < 0.4:
                merged[-1] = (merged[-1][0], s1)
            else:
                merged.append((s0, s1))
        for s0, s1 in merged:
            if s1 - s0 < 0.3:
                continue
            nxt = next((w for w in words if w["sid"] == sessions[si]["sid"] and w["s0"] >= s1), None)
            o0 = e["out_t0"] + (s0 - e["src_t0"])
            words.append({"k": pk, "text": "(…)", "t0": round(o0, 3), "t1": round(o0 + s1 - s0, 3),
                          "sid": sessions[si]["sid"], "s0": round(s0, 3), "s1": round(s1, 3),
                          "item": nxt["item"] if nxt else None, "cut": False, "unheard": True})
            pk -= 1
    words.sort(key=lambda w: (w["t0"], w["k"]))
    from .fx import FX
    out = {"duration": round(total, 3), "words": words,
           "fx": [[k, v[0]] for k, v in FX.items()],
           "sfx": [{"at": pl["at"], "role": pl["role"], "text": pl["text"], "item": pl["item"]} for pl in sfx_plan],
           "items": [{"id": it["id"], "kind": it["kind"], "text": it.get("text") or ""}
                     for it in items if it["kind"] == "say"]}
    json.dump(out, open(os.path.join(project, "build", "transcript.json"), "w"))


def nominal_plan(project, sec_per_word=0.4):
    """SFX plan from the script alone (no recording yet), for sourcing clips up front."""
    items, words = script.load(os.path.join(project, "script.md"))
    wt, t = [], 1.0
    for w in words:
        wt.append([round(t, 3), round(t + sec_per_word * 0.8, 3)])
        t += sec_per_word
    return plan_sfx(items, words, wt, t)


def attach_sources(plan, sources):
    """Attach sourced clips (keyed by role) to a timed plan."""
    return [dict(pl, sfx=sources.get(pl.get("role"))) for pl in plan]
