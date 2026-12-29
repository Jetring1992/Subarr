"""Whisper's own process: starts for work, stops when idle.  Run: python -m tests.test_worker"""
import os
import sys
import tempfile
import time

os.environ.setdefault("SUBARR_CONFIG", tempfile.mkdtemp(prefix="subarr-worker-test-"))
os.environ["SUBARR_FAKE_WHISPER"] = "1"   # the child answers without loading a model

import numpy as np  # noqa: E402

from app import asr  # noqa: E402

ok = True


def check(cond, msg):
    global ok
    print(("PASS " if cond else "FAIL ") + msg)
    ok = ok and bool(cond)


b = asr.backend
check(not b.running(), "nothing runs before there's work (no GPU held at start)")
t = b.transcribe(np.zeros(16000 * 3, dtype=np.float32), "small", language="en")
pid1 = b._proc.pid if b._proc else None
check(t.language == "en" and b.running() and pid1 != os.getpid(), f"transcription runs in its own process (pid {pid1})")
b.transcribe(np.zeros(16000, dtype=np.float32), "small")
check(b._proc.pid == pid1, "the process is reused while there's work")
b._last_used = time.time() - b.idle_seconds() - 1
b.reap_once()
check(not b.running(), "after the idle time it stops (GPU released)")
b.transcribe(np.zeros(16000, dtype=np.float32), "small")
check(b.running() and b._proc.pid != pid1, "the next job starts a fresh one")
b._proc.kill()
b._proc.wait(5)
t = b.transcribe(np.zeros(16000, dtype=np.float32), "small")
check(t.language == "en", "if the process dies (e.g. out of memory), the next job starts it again")
# the Stop button: a long transcription is stopped right away
import threading  # noqa: E402
os.environ["SUBARR_FAKE_WHISPER_DELAY"] = "20"
b.unload()
threading.Timer(1.5, b.cancel).start()
t0, got = time.time(), None
try:
    b.transcribe(np.zeros(16000, dtype=np.float32), "small")
except asr.Cancelled:
    got = "cancelled"
check(got == "cancelled" and time.time() - t0 < 10, f"Stop ends a running transcription ({time.time() - t0:.1f}s)")
os.environ["SUBARR_FAKE_WHISPER_DELAY"] = "0"
b.unload()
t = b.transcribe(np.zeros(16000, dtype=np.float32), "small")
check(t.language == "en", "and the next job runs normally")
# long speech detection runs in the worker, in pieces, from a file on disk
from app import media  # noqa: E402
from tests import fixtures  # noqa: E402
d = tempfile.mkdtemp()
fixtures.build(d, minutes=12)
with media.AudioFile(os.path.join(d, "episode.mkv"), 0) as af:
    regions = b.vad_long(af.samples)
    direct = b.vad(np.array(af.samples))
check(len(regions) > 3 and abs(len(regions) - len(direct)) <= max(2, len(direct) // 10),
      f"speech found in the worker matches the direct way ({len(regions)} vs {len(direct)})")
b.unload()
check(not b.running(), "unload stops it")
print("ALL PASSED" if ok else "SOME TESTS FAILED")
sys.exit(0 if ok else 1)
