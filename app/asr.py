"""Speech: voice activity (Silero VAD, bundled with faster-whisper) and Whisper transcription with word timings.

Everything else in Subarr talks to speech through `backend`, so tests can swap in a fake.
"""
import logging
import os
import threading
from dataclasses import dataclass

import numpy as np

from . import settings

log = logging.getLogger("subarr.asr")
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


def cuda_ok():
    try:
        import ctranslate2
        return ctranslate2.get_cuda_device_count() > 0
    except Exception:  # noqa: BLE001
        return False


def device():
    d = (settings.get("whisper_device") or "auto").lower()
    if d == "cuda" or (d == "auto" and cuda_ok()):
        return "cuda"
    return "cpu"


class WhisperBackend:
    def __init__(self):
        self._model = None
        self._key = None
        self._lock = threading.Lock()

    def model(self, name):
        dev = device()
        key = (name, dev)
        with self._lock:
            if self._key != key:
                from faster_whisper import WhisperModel  # heavy import, only when needed
                self._model = None  # free the old one first (RAM/VRAM)
                kw = {"device": dev, "compute_type": "float16" if dev == "cuda" else "int8",
                      "cpu_threads": int(settings.get("cpu_threads") or 0)}
                try:  # baked into the image: no network needed
                    self._model = WhisperModel(name, local_files_only=True, download_root=MODEL_DIR, **kw)
                except Exception:  # noqa: BLE001 - another size was picked: fetch it once into /config/models
                    log.info("loading/downloading Whisper model %s into %s", name, EXTRA_MODEL_DIR)
                    os.makedirs(EXTRA_MODEL_DIR, exist_ok=True)
                    self._model = WhisperModel(name, download_root=EXTRA_MODEL_DIR, **kw)
                self._key = key
            return self._model

    def vad(self, samples, min_silence_ms=300):
        """Speech regions in seconds: [(start, end)]."""
        if samples.size < SR // 2:
            return []
        from faster_whisper.vad import VadOptions, get_speech_timestamps
        opts = VadOptions(min_silence_duration_ms=min_silence_ms, speech_pad_ms=100, min_speech_duration_ms=150)
        return [(s["start"] / SR, s["end"] / SR) for s in get_speech_timestamps(samples, opts)]

    def transcribe(self, samples, model_name, language=None, task="transcribe", full=False, hotwords=None):
        m = self.model(model_name)
        segs, info = m.transcribe(
            samples, language=language, task=task, word_timestamps=True, vad_filter=True, hotwords=hotwords or None,
            vad_parameters={"min_silence_duration_ms": 500, "speech_pad_ms": 200},
            beam_size=5 if full else 2, condition_on_previous_text=False,
            hallucination_silence_threshold=2.0 if full else None)
        words, segments = [], []
        for s in segs:
            segments.append((s.start, s.end, s.text.strip(), float(s.no_speech_prob)))
            for w in s.words or []:
                words.append(Word(float(w.start), float(w.end), w.word, float(w.probability)))
        return Transcript(words, segments, info.language, float(info.language_probability))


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
