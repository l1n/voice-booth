"""whisper.cpp wrappers: offline word-timestamped transcription, and a warm
whisper-server for live position tracking while recording."""
import json, os, re, subprocess, tempfile, time, urllib.request, uuid
import numpy as np
import soundfile as sf

from .paths import ROOT, BIN, MODELS
from .asr_models import VAD, ALL_MODELS, LIVE_PORT
# BOOTH_NO_GPU=1: whisper on the CPU (CI runners' virtual GPUs are far slower than their CPUs)
NO_GPU = ["-ng"] if os.environ.get("BOOTH_NO_GPU") == "1" else []


def _threads(n):
    """At most one whisper thread per core: its workers spin while they wait, so asking for more
    than the machine has (8 on a 3-core CI runner) slows it down a hundredfold."""
    return max(1, min(n, os.cpu_count() or n))
# whisper.cpp's own model repos; anything not listed comes from ggerganov/whisper.cpp
MODEL_URLS = {VAD: "https://huggingface.co/ggml-org/whisper-vad/resolve/main/ggml-silero-v5.1.2.bin"}

_SKIP = re.compile(r"^[\[(*].*[\])*]$")  # [BLANK_AUDIO], (laughing), *sighs*


def model_path(name, log=None, on_progress=None):
    """models/ggml-<name>.bin, downloaded the first time it's needed.
    on_progress(done_bytes, total_bytes) is called while downloading."""
    p = os.path.join(MODELS, f"ggml-{name}.bin")
    if not os.path.exists(p):
        url = MODEL_URLS.get(name, f"https://huggingface.co/ggerganov/whisper.cpp/resolve/main/ggml-{name}.bin")
        os.makedirs(MODELS, exist_ok=True)
        (log or print)(f"downloading whisper model {name} ({url}) …")
        tmp = p + ".part"
        hook = (lambda n, bs, total: on_progress(min(n * bs, total), total)) if on_progress else None
        urllib.request.urlretrieve(url, tmp, reporthook=hook)
        os.replace(tmp, p)
    return p


def _to16k(x, sr):
    from .dsp import resample_poly
    from math import gcd
    g = gcd(int(sr), 16000)
    return resample_poly(x, 16000 // g, int(sr) // g).astype(np.float32)


def transcribe(x, sr, model="small.en", vad=True, threads=8, log=None, on_progress=None):
    """x: mono float audio. Returns [{t0, t1, text, p}] in seconds.
    on_progress(frac) is called as whisper works through the audio."""
    with tempfile.TemporaryDirectory() as td:
        wav = os.path.join(td, "in.wav")
        sf.write(wav, _to16k(x, sr), 16000, subtype="PCM_16")
        out = os.path.join(td, "out")
        cmd = [os.path.join(BIN, "whisper-cli"), "-m", model_path(model), "-f", wav,
               "-ojf", "-of", out, "-ml", "1", "-sow", "--dtw", model,
               "-t", str(_threads(threads)), "-np", "-sns", "-pp"] + NO_GPU
        if vad:
            cmd += ["--vad", "-vm", model_path(VAD), "-vsd", "300", "-vp", "120"]
        t = time.time()
        p = subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True, bufsize=1)
        err = []
        for line in p.stderr:
            m = re.search(r"progress =\s*(\d+)%", line)
            if m:
                if on_progress:
                    on_progress(int(m.group(1)) / 100.0)
            else:
                err.append(line)
        if p.wait() != 0:
            raise RuntimeError("whisper-cli failed:\n" + "".join(err)[-2000:])
        if log:
            log(f"asr {model}: {len(x)/sr:.1f}s audio in {time.time()-t:.1f}s")
        d = json.load(open(out + ".json"))
    words = []
    for seg in d.get("transcription", []):
        text = seg.get("text", "").strip()
        if not text or _SKIP.match(text):
            continue
        toks = [tk for tk in seg.get("tokens", []) if not tk.get("text", "").startswith("[_")]
        p = float(np.mean([tk.get("p", 1.0) for tk in toks])) if toks else 1.0
        words.append({"t0": seg["offsets"]["from"] / 1000.0, "t1": seg["offsets"]["to"] / 1000.0,
                      "text": text, "p": round(p, 3)})
    # guard against zero/negative-length words from DTW edge cases
    for w in words:
        if w["t1"] <= w["t0"]:
            w["t1"] = w["t0"] + 0.08
    return words


class LiveServer:
    """Keeps whisper-server warm with a small model for low-latency live tracking."""

    def __init__(self, model="base.en", port=LIVE_PORT, threads=4):
        self.port = port
        self.cmd = [os.path.join(BIN, "whisper-server"), "-m", model_path(model), "--port", str(port),
                    "--host", "127.0.0.1", "-t", str(_threads(threads)), "-sns", "-nt"] + NO_GPU
        self._start(wait=True)

    def _start(self, wait):
        self.proc = subprocess.Popen(self.cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        self.started = time.monotonic()
        for _ in range(100 if wait else 0):
            try:
                urllib.request.urlopen(f"http://127.0.0.1:{self.port}/", timeout=0.5)
                break
            except Exception:
                time.sleep(0.15)

    def text(self, x, sr):
        import io
        if self.proc.poll() is not None:
            # it died: bring it back (this window is lost while the model loads)
            if time.monotonic() - self.started > 2:
                self._start(wait=False)
            return ""
        buf = io.BytesIO()
        sf.write(buf, _to16k(x, sr), 16000, format="WAV", subtype="PCM_16")
        boundary = uuid.uuid4().hex
        body = b"".join([
            f'--{boundary}\r\nContent-Disposition: form-data; name="file"; filename="a.wav"\r\n'
            f"Content-Type: audio/wav\r\n\r\n".encode(), buf.getvalue(), b"\r\n",
            f'--{boundary}\r\nContent-Disposition: form-data; name="response_format"\r\n\r\njson\r\n'.encode(),
            f'--{boundary}\r\nContent-Disposition: form-data; name="temperature"\r\n\r\n0.0\r\n'.encode(),
            f"--{boundary}--\r\n".encode()])
        req = urllib.request.Request(f"http://127.0.0.1:{self.port}/inference", data=body,
                                     headers={"Content-Type": f"multipart/form-data; boundary={boundary}"})
        try:
            return json.load(urllib.request.urlopen(req, timeout=10)).get("text", "")
        except Exception:
            return ""

    def close(self):
        if self.proc and self.proc.poll() is None:
            self.proc.terminate()
