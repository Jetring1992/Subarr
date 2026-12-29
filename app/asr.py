"""Speech: voice activity (Silero VAD, bundled with faster-whisper) and Whisper transcription with word timings.

Everything else in Subarr talks to speech through `backend`, so tests can swap in a fake.
"""
import logging
import os
import threading
import time
from dataclasses import dataclass

import numpy as np

from . import settings

log = logging.getLogger("subarr.asr")


class Cancelled(BaseException):
    """Whisper was stopped by the Stop button."""
MODEL_DIR = os.environ.get("WHISPER_MODEL_DIR", "/opt/whisper")          # baked into the image (read-only)
EXTRA_MODEL_DIR = os.path.join(os.environ.get("SUBARR_CONFIG", "/config"), "models")  # other sizes, downloaded once
SR = 16000
MODELS = ("tiny", "base", "small", "medium", "large-v3-turbo", "large-v3")
GEN_MODELS = ("auto",) + MODELS


def generate_model():
    """The model for full generation. "auto": large-v3-turbo with a GPU, small on a CPU."""
    m = settings.get("generate_model") or "auto"
    if m == "auto":
        return "large-v3-turbo" if device() == "cuda" else "small"
    return m


@dataclass
class Word:
    start: float
    end: float
    text: str
    prob: float = 1.0


@dataclass
class Transcript:
    words: list           # [Word]
    segments: list        # [(start, end, text, no_speech_prob)]
    language: str         # Whisper code, e.g. "en"
    language_prob: float


def available():
    try:
        import faster_whisper  # noqa: F401
        return True
    except ImportError:
        return False


_cuda = None


def cuda_ok():
    """Is there a usable NVIDIA GPU? Asked once, in a throwaway process, so the main process never opens the GPU."""
    global _cuda
    if _cuda is None:
        import subprocess
        import sys
        try:
            r = subprocess.run([sys.executable, "-c", "import ctranslate2; print(ctranslate2.get_cuda_device_count())"],
                               capture_output=True, text=True, timeout=60)
            _cuda = r.returncode == 0 and r.stdout.strip().isdigit() and int(r.stdout.strip()) > 0
        except (OSError, subprocess.TimeoutExpired):
            _cuda = False
    return _cuda


def device():
    d = (settings.get("whisper_device") or "auto").lower()
    if d == "cuda" or (d == "auto" and cuda_ok()):
        return "cuda"
    return "cpu"


class WhisperBackend:
    """Whisper runs in a child process (asr_worker) that's stopped after a few idle minutes, so an idle Subarr
    holds no GPU memory (or RAM) and doesn't show up as a GPU user. Voice detection stays in this process: it's
    small and CPU-only."""

    def __init__(self):
        self._proc = None
        self._conn = None
        self._cancel = False
        self._lock = threading.Lock()
        self._last_used = 0.0
        self.busy = False
        threading.Thread(target=self._reaper, daemon=True, name="whisper-reaper").start()

    # -------------------------------------------------------------- the child process
    def _start(self):
        """Start `python -m app.asr_worker` and connect to it over a private unix socket."""
        import secrets
        import subprocess
        import sys
        import tempfile
        from multiprocessing.connection import Listener
        key = secrets.token_bytes(32)
        sock_dir = tempfile.mkdtemp(prefix="subarr-whisper-", dir=os.environ.get("SUBARR_TMP") or None)
        addr = os.path.join(sock_dir, "s")
        listener = Listener(addr, family="AF_UNIX", authkey=key)
        try:
            root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
            self._proc = subprocess.Popen([sys.executable, "-m", "app.asr_worker", addr, EXTRA_MODEL_DIR], cwd=root,
                                          stdin=subprocess.PIPE, env=dict(os.environ, WHISPER_MODEL_DIR=MODEL_DIR))
            self._proc.stdin.write((key.hex() + "\n").encode())
            self._proc.stdin.close()
            sock = getattr(getattr(listener, "_listener", None), "_socket", None)
            if sock is not None:
                sock.settimeout(120)  # don't hang forever if the process can't start
            self._conn = listener.accept()
        except Exception:
            if self._proc and self._proc.poll() is None:
                self._proc.kill()
            self._proc, self._conn = None, None
            raise RuntimeError("couldn't start the Whisper process") from None
        finally:
            listener.close()
            try:
                os.rmdir(sock_dir)
            except OSError:
                pass
        log.info("Whisper process started (pid %s)", self._proc.pid)

    def _stop(self, why=""):
        if self._proc is None:
            return
        try:
            self._conn.send(("quit", None))
            self._proc.wait(10)
        except Exception:  # noqa: BLE001 - already gone / not answering
            pass
        if self._proc.poll() is None:
            self._proc.kill()
            self._proc.wait(5)
        try:
            self._conn.close()
        except Exception:  # noqa: BLE001
            pass
        log.info("Whisper process stopped%s", f" ({why})" if why else "")
        self._proc, self._conn = None, None

    def running(self):
        return self._proc is not None and self._proc.poll() is None

    def idle_seconds(self):
        return max(0, int(float(settings.get("whisper_idle_minutes") or 5) * 60))

    def _reaper(self):
        while True:
            time.sleep(15)
            try:
                self.reap_once()
            except Exception:  # noqa: BLE001
                log.exception("whisper reaper")

    def reap_once(self):
        if not self._lock.acquire(blocking=False):
            return  # working right now
        try:
            if self.running() and not self.busy and time.time() - self._last_used > self.idle_seconds():
                self._stop("idle: GPU/memory released")
        finally:
            self._lock.release()

    def unload(self):
        with self._lock:
            self._stop("asked to")

    def cancel(self):
        """Stop what Whisper is doing right now (the Stop button). The process is killed, not asked: a long
        transcription doesn't read messages. It starts again on the next request."""
        proc = self._proc
        if self.busy and proc is not None and proc.poll() is None:
            self._cancel = True
            try:
                proc.kill()
            except OSError:
                pass

    def _call(self, cmd, arg):
        with self._lock:
            self.busy, self._cancel = True, False
            try:
                for attempt in (1, 2):
                    if not self.running():
                        self._start()
                    try:
                        self._conn.send((cmd, arg))
                        status, res = self._conn.recv()
                        break
                    except (EOFError, OSError, BrokenPipeError):
                        if self._cancel:
                            self._stop("stopped by you")
                            raise Cancelled() from None
                        self._stop("it crashed")  # e.g. out of memory: start fresh once
                        if attempt == 2:
                            raise RuntimeError("the Whisper process stopped unexpectedly (out of memory?)")
                if status != "ok":
                    raise RuntimeError(res)
                return res
            finally:
                self.busy = False
                self._last_used = time.time()

    def vad(self, samples, min_silence_ms=300):
        """Speech regions in seconds: [(start, end)]."""
        if samples.size < SR // 2:
            return []
        from faster_whisper.vad import VadOptions, get_speech_timestamps
        opts = VadOptions(min_silence_duration_ms=min_silence_ms, speech_pad_ms=100, min_speech_duration_ms=150)
        return [(s["start"] / SR, s["end"] / SR) for s in get_speech_timestamps(samples, opts)]

    def vad_long(self, samples, min_silence_ms=300):
        """Speech regions of a whole file, worked out in the Whisper process (released when idle) in pieces, so
        Subarr's own memory doesn't grow with the length of the film."""
        path = getattr(samples, "filename", None)
        if path is None:
            return self.vad(samples, min_silence_ms)
        return [tuple(x) for x in self._call("vad", {"path": path, "min_silence_ms": min_silence_ms})]

    def transcribe(self, samples, model_name, language=None, task="transcribe", full=False, hotwords=None):
        import tempfile
        mapped = getattr(samples, "filename", None)   # a whole track already on disk: Whisper reads it from there
        if mapped:
            path = None
        else:
            with tempfile.NamedTemporaryFile(suffix=".npy", dir=os.environ.get("SUBARR_TMP") or None,
                                             delete=False) as fh:
                path = fh.name
        try:
            if path:
                np.save(path, np.ascontiguousarray(samples, dtype=np.float32))
            res = self._call("transcribe", {
                "path": mapped or path, "model": model_name, "device": device(),
                "cpu_threads": int(settings.get("cpu_threads") or 0),
                "language": language, "task": task, "full": full, "hotwords": hotwords})
        finally:
            if path:
                try:
                    os.remove(path)
                except OSError:
                    pass
        words = [Word(*w) for w in res["words"]]
        return Transcript(words, [tuple(x) for x in res["segments"]], res["language"], res["language_probability"])


backend = WhisperBackend()


def speech_mask(regions, t0, t1, hz=100):
    """Boolean array sampling [t0, t1) at hz: True where speech."""
    n = max(1, int(round((t1 - t0) * hz)))
    m = np.zeros(n, dtype=bool)
    for s, e in regions:
        a, b = int(round((s - t0) * hz)), int(round((e - t0) * hz))
        a, b = max(0, a), min(n, b)
        if b > a:
            m[a:b] = True
    return m


def selftest():
    """Diagnostics: can the model load and run?"""
    try:
        name = settings.get("check_model") or "small"
        backend.transcribe(np.zeros(SR, dtype=np.float32), name)
        return True, f"{name} model loaded on {device()}"
    except Exception as e:  # noqa: BLE001
        return False, f"{e.__class__.__name__}: {str(e)[:200]}"
