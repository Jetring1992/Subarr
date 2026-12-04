"""Whisper in its own process.

The model (and on a GPU the CUDA context) lives only as long as this process. Subarr starts it when there's
transcription to do and stops it after a few idle minutes, so an idle Subarr holds no GPU memory and doesn't show
up as a GPU user. Messages over a multiprocessing pipe:

  ("transcribe", {...})  -> ("ok", result dict) | ("error", message)
  ("ping", None)         -> ("ok", None)
  ("quit", None)
Audio is passed as a path to a .npy file (an episode is ~170 MB of samples: too much to pickle around).
"""
import os
import time


def main():
    """Entry point: python -m app.asr_worker <socket path> (auth key on stdin)."""
    import sys
    from multiprocessing.connection import Client
    addr = sys.argv[1]
    key = bytes.fromhex(sys.stdin.readline().strip())
    conn = Client(addr, family="AF_UNIX", authkey=key)
    try:
        serve(conn, os.environ.get("WHISPER_MODEL_DIR", "/opt/whisper"), sys.argv[2])
    finally:
        conn.close()


def serve(conn, model_dir, extra_dir):
    import numpy as np
    model, key = None, None
    fake = os.environ.get("SUBARR_FAKE_WHISPER") == "1"   # tests: exercise the process plumbing without a model
    while True:
        try:
            cmd, arg = conn.recv()
        except EOFError:
            return
        if cmd == "quit":
            return
        if cmd == "ping":
            conn.send(("ok", None))
            continue
        try:
            samples = np.load(arg["path"])
            if fake:
                time.sleep(float(os.environ.get("SUBARR_FAKE_WHISPER_DELAY") or 0))
                conn.send(("ok", {"words": [], "segments": [(0.0, samples.size / 16000, "", 0.9)],
                                  "language": "en", "language_probability": 1.0, "pid": os.getpid()}))
                continue
            k = (arg["model"], arg["device"])
            if key != k:
                from faster_whisper import WhisperModel
                model = None
                kw = {"device": arg["device"], "compute_type": "float16" if arg["device"] == "cuda" else "int8",
                      "cpu_threads": arg["cpu_threads"]}
                try:  # baked into the image: no network needed
                    model = WhisperModel(arg["model"], local_files_only=True, download_root=model_dir, **kw)
                except Exception:  # noqa: BLE001 - another size: fetch it once into /config/models
                    os.makedirs(extra_dir, exist_ok=True)
                    model = WhisperModel(arg["model"], download_root=extra_dir, **kw)
                key = k
            full = arg["full"]
            segs, info = model.transcribe(
                samples, language=arg["language"], task=arg["task"], word_timestamps=True, vad_filter=True,
                hotwords=arg["hotwords"] or None,
                vad_parameters={"min_silence_duration_ms": 500, "speech_pad_ms": 200},
                beam_size=5 if full else 2, condition_on_previous_text=False,
                hallucination_silence_threshold=2.0 if full else None)
            words, segments = [], []
            for s in segs:
                segments.append((s.start, s.end, s.text.strip(), float(s.no_speech_prob)))
                for w in s.words or []:
                    words.append((float(w.start), float(w.end), w.word, float(w.probability)))
            conn.send(("ok", {"words": words, "segments": segments, "language": info.language,
                              "language_probability": float(info.language_probability), "pid": os.getpid()}))
        except Exception as e:  # noqa: BLE001 - report it; the parent decides
            conn.send(("error", f"{e.__class__.__name__}: {e}"))


if __name__ == "__main__":
    main()
