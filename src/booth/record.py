"""The recording booth. Captures mic audio to a session, shows the whole script with
a live cursor, and lets the performer drop retake markers. ASR take-resolution happens
later in `booth build`; here we only capture clean audio + markers + a live preview.

Keys while recording:
  [space]  drop a retake marker here (like a clap: "scrap what I just said, taking it again")
  [n]      jump the on-screen cursor to the next line (if the live tracker lags)
  [p]      back up the cursor one line
  [q]      stop and save the session   (Ctrl-C also saves)
"""
import json, os, queue, sys, threading, time
import numpy as np
import soundfile as sf

from . import live, script

SR = 48000
BLK = 2400  # 50 ms


def _ts():
    return time.strftime("%Y%m%d-%H%M%S")


class Recorder:
    def __init__(self, project, device=None, live_model="base.en"):
        self.project = project
        self.device = device
        self.live_model = live_model
        self.items, self.words = script.load(os.path.join(project, "script.md"))
        self.q = queue.Queue()
        self.chunks = []
        self.n = 0
        self.markers = []            # seconds from session start
        self.roomtone = None
        self.start_wall = None
        self.level_db = -90.0
        self.running = False
        self.tracker = live.Tracker(self.words)
        self.last_text = ""

    # --- audio ---------------------------------------------------------------
    def _cb(self, indata, frames, t, status):
        mono = indata[:, 0].copy()
        self.chunks.append(mono)
        self.n += len(mono)
        rms = float(np.sqrt((mono ** 2).mean()) + 1e-9)
        self.level_db = 20 * np.log10(rms)
        self.q.put(mono)

    def _elapsed(self):
        return self.n / SR

    def all_audio(self):
        return np.concatenate(self.chunks) if self.chunks else np.zeros(0, np.float32)

    # --- live ASR thread -----------------------------------------------------
    def _live_loop(self, server):
        import collections
        ring = collections.deque(maxlen=int(8 * SR))
        drained = 0
        while self.running:
            try:
                while True:
                    ring.extend(self.q.get_nowait())
            except queue.Empty:
                pass
            if len(ring) >= int(1.5 * SR):
                buf = np.array(ring, dtype=np.float32)
                txt = server.text(buf, SR)
                if txt.strip():
                    self.last_text = txt.strip()
                    self.tracker.update(txt)
            time.sleep(1.2)

    # --- capture helpers -----------------------------------------------------
    def capture_roomtone(self, seconds=3.0):
        import sounddevice as sd
        print(f"Capturing {seconds:.0f}s of room tone — stay quiet…", flush=True)
        rt = sd.rec(int(seconds * SR), samplerate=SR, channels=1, device=self.device, dtype="float32")
        sd.wait()
        a0 = self.n / SR
        self.chunks.append(rt[:, 0].copy())
        self.n += len(rt)
        self.roomtone = [round(a0, 3), round(self.n / SR, 3)]
        from .claps import features
        f = features(rt[:, 0], SR)
        print("Room tone captured.", flush=True)

    # --- save ----------------------------------------------------------------
    def save(self):
        sid = _ts()
        d = os.path.join(self.project, "sessions", sid)
        os.makedirs(d, exist_ok=True)
        audio = self.all_audio()
        sf.write(os.path.join(d, "audio.flac"), audio, SR, subtype="PCM_24")
        meta = {"sr": SR, "roomtone": self.roomtone, "markers": self.markers,
                "duration": round(len(audio) / SR, 3), "live_model": self.live_model,
                "recorded": time.strftime("%Y-%m-%d %H:%M:%S")}
        json.dump(meta, open(os.path.join(d, "session.json"), "w"), indent=1)
        return sid, d, meta


# ---------------------------------------------------------------------------
# Interactive curses booth

def _wrap(s, w):
    out, line = [], ""
    for word in s.split():
        if len(line) + len(word) + 1 > w:
            out.append(line); line = word
        else:
            line = (line + " " + word).strip()
    out.append(line)
    return out or [""]


def run_booth(project, device=None, live_model="base.en", roomtone=3.0, no_live=False):
    import sounddevice as sd
    rec = Recorder(project, device=device, live_model=live_model)
    if roomtone > 0:
        rec.capture_roomtone(roomtone)

    server = None
    if not no_live:
        try:
            from .asr import LiveServer
            server = LiveServer(model=live_model)
        except Exception as e:
            print("live preview unavailable:", e)

    rec.running = True
    stream = sd.InputStream(samplerate=SR, channels=1, blocksize=BLK,
                            device=device, dtype="float32", callback=rec._cb)
    stream.start()
    rec.start_wall = time.time()
    lt = None
    if server:
        lt = threading.Thread(target=rec._live_loop, args=(server,), daemon=True)
        lt.start()

    import curses

    def ui(scr):
        curses.curs_set(0)
        scr.nodelay(True)
        curses.start_color(); curses.use_default_colors()
        curses.init_pair(1, curses.COLOR_BLACK, curses.COLOR_GREEN)   # cursor line
        curses.init_pair(2, curses.COLOR_GREEN, -1)                   # done
        curses.init_pair(3, curses.COLOR_YELLOW, -1)                  # sfx
        curses.init_pair(4, curses.COLOR_CYAN, -1)                    # status
        curses.init_pair(5, curses.COLOR_MAGENTA, -1)                 # markers/listener
        # map each script item to the global word index where it starts
        item_word0 = {}
        gi = 0
        for w in rec.words:
            item_word0.setdefault(w["item"], gi); gi += 1
        # precompute a display line per item
        disp = []
        for it in rec.items:
            if it["kind"] == "say":
                disp.append(("say", it, it.get("w0", 0)))
            elif it["kind"] == "gap":
                disp.append(("gap", it, None))
            else:
                disp.append(("sfx", it, None))
        while rec.running:
            try:
                ch = scr.getch()
            except Exception:
                ch = -1
            if ch in (ord("q"), 27):
                rec.running = False; break
            elif ch == ord(" "):
                rec.markers.append(round(rec._elapsed(), 3))
            elif ch == ord("n"):
                rec.tracker.pos = min(len(rec.words), rec.tracker.pos + 1)
            elif ch == ord("p"):
                rec.tracker.pos = max(0, rec.tracker.pos - 1)

            H, W = scr.getmaxyx()
            scr.erase()
            el = rec._elapsed()
            meter = max(0, min(30, int((rec.level_db + 60) / 2)))
            bar = "#" * meter + "-" * (30 - meter)
            head = (f" REC {int(el)//60:02d}:{int(el)%60:02d}  [{bar}] {rec.level_db:5.1f}dB"
                    f"  markers:{len(rec.markers)}  pos {rec.tracker.pos}/{len(rec.words)}")
            scr.addnstr(0, 0, head.ljust(W), W, curses.color_pair(4) | curses.A_BOLD)
            scr.addnstr(1, 0, " SPACE=retake marker  n/p=nudge cursor  q=stop & save".ljust(W), W, curses.A_DIM)

            # find the display item containing the current cursor word
            cur_item = None
            for i, (k, it, w0) in enumerate(disp):
                if k == "say" and it.get("w0", 0) <= rec.tracker.pos < it.get("w1", 0):
                    cur_item = i; break
            if cur_item is None:
                cur_item = max(0, sum(1 for k, it, _ in disp
                                      if k == "say" and it.get("w1", 0) <= rec.tracker.pos) - 1)
            top = 3
            avail = H - top - 2
            # center the current item
            start = max(0, cur_item - avail // 3)
            row = top
            idx = start
            while row < H - 2 and idx < len(disp):
                k, it, w0 = disp[idx]
                done = k == "say" and it.get("w1", 0) <= rec.tracker.pos
                if k == "gap":
                    text, attr = "   [ … listener … ]", curses.color_pair(5) | curses.A_DIM
                    lines = [text]
                elif k == "sfx":
                    cues = "; ".join(it.get("cues", []) + it.get("nonverbals", []) +
                                     ([it["scene"]] if it.get("scene") else []))
                    lines = _wrap("   ▸ " + (cues or "sfx"), W - 2)
                    attr = curses.color_pair(3)
                else:
                    tone = (" (" + ", ".join(it["tones"]) + ")") if it.get("tones") else ""
                    lines = _wrap(it["text"] + tone, W - 2)
                    attr = (curses.color_pair(1) if idx == cur_item else
                            curses.color_pair(2) if done else curses.A_NORMAL)
                for ln in lines:
                    if row >= H - 2:
                        break
                    scr.addnstr(row, 0, ln.ljust(W) if idx == cur_item else ln, W, attr)
                    row += 1
                idx += 1
            tail = (" heard: " + rec.last_text)[: W - 1]
            scr.addnstr(H - 1, 0, tail.ljust(W), W, curses.color_pair(4) | curses.A_DIM)
            scr.refresh()
            time.sleep(0.08)

    try:
        curses.wrapper(ui)
    except KeyboardInterrupt:
        pass
    finally:
        rec.running = False
        time.sleep(0.2)
        stream.stop(); stream.close()
        if server:
            server.close()
    sid, d, meta = rec.save()
    print(f"\nSaved session {sid}: {meta['duration']:.1f}s, {len(meta['markers'])} markers -> {d}")
    print(f"Next: booth build {os.path.basename(project)}")
    return sid
