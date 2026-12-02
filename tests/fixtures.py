"""Builds a synthetic "episode" with real speech (espeak-ng) and known-correct subtitle timings.

Used by the sync tests: no Whisper model download needed. Voice detection is real (Silero, bundled with
faster-whisper); Whisper itself is simulated from the known script so tests are fast and deterministic.
"""
import os
import random
import shutil
import subprocess
import tempfile
import wave

import numpy as np

SR = 16000
SUBJ = ["the captain", "my brother", "the old doctor", "our neighbor", "the detective", "a stranger", "the teacher",
        "her father", "the pilot", "the mayor", "your cousin", "the engineer", "the waiter", "a young soldier"]
VERB = ["found", "lost", "repaired", "painted", "stole", "opened", "carried", "hid", "sold", "burned", "measured",
        "photographed", "returned", "forgot"]
OBJ = ["the blue box", "a broken radio", "the station keys", "an old map", "the silver car", "three letters",
       "the kitchen door", "a wooden chair", "the secret files", "a red umbrella", "the garden gate", "two tickets"]
WHEN = ["last night", "on Tuesday", "before the storm", "after dinner", "near the bridge", "at the harbor",
        "in the library", "behind the hospital", "during the parade", "this morning"]


def sentences(n, seed):
    rnd = random.Random(seed)
    out = set()
    while len(out) < n:
        s = f"{rnd.choice(SUBJ)} {rnd.choice(VERB)} {rnd.choice(OBJ)} {rnd.choice(WHEN)}"
        out.add(s[0].upper() + s[1:] + ".")
    return sorted(out, key=lambda _: rnd.random())


def say(text, path):
    subprocess.run(["espeak-ng", "-s", "165", "-w", path, text], check=True, capture_output=True)
    with wave.open(path) as w:
        sr, frames = w.getframerate(), w.readframes(w.getnframes())
    a = np.frombuffer(frames, dtype=np.int16).astype(np.float32) / 32768
    if sr != SR:
        idx = np.round(np.arange(0, len(a), sr / SR)).astype(int)
        a = a[idx[idx < len(a)]]
    nz = np.nonzero(np.abs(a) > 0.01)[0]
    return a[nz[0]:nz[-1] + 1] if nz.size else a


def build(dest_dir, minutes=25, seed=1, music=(1200, 1320)):
    """Writes episode.mkv; returns script [(start, end, text)] and music cues."""
    rnd = random.Random(seed)
    tmp = tempfile.mkdtemp()
    total = int(minutes * 60 * SR)
    track = (np.random.default_rng(seed).normal(0, 0.003, total)).astype(np.float32)  # room tone
    script, t = [], 3.0
    pool = sentences(600, seed)
    i = 0
    while t < minutes * 60 - 8:
        if music[0] <= t < music[1]:  # a "concert": loud tones, no talking, lyric cues
            n = int((music[1] - t) * SR)
            tt = np.arange(n) / SR
            tone = 0.25 * np.sin(2 * np.pi * 220 * tt) * (0.6 + 0.4 * np.sin(2 * np.pi * 0.5 * tt))
            tone += 0.15 * np.sin(2 * np.pi * 330 * tt) + np.random.default_rng(2).normal(0, 0.05, n)
            a = int(t * SR)
            track[a:a + n] += tone[: total - a].astype(np.float32)
            t = music[1] + 2
            continue
        text = pool[i % len(pool)]
        i += 1
        wav = os.path.join(tmp, f"{i}.wav")
        a = say(text, wav)
        s = int(t * SR)
        if s + a.size >= total:
            break
        track[s:s + a.size] += a * 0.8
        script.append((t, t + a.size / SR, text))
        # a pause: mostly short, sometimes a scene break
        t += a.size / SR + rnd.choice([0.4, 0.6, 0.8, 1.0, 1.5, 2.0, 3.0, 6.0])
    pcm = (np.clip(track, -1, 1) * 32767).astype(np.int16)
    wav = os.path.join(tmp, "all.wav")
    with wave.open(wav, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(SR)
        w.writeframes(pcm.tobytes())
    out = os.path.join(dest_dir, "episode.mkv")
    subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", f"color=c=black:s=160x90:r=1:d={minutes * 60}",
                    "-i", wav, "-c:v", "libx264", "-preset", "ultrafast", "-c:a", "aac", "-b:a", "48k",
                    "-metadata:s:a:0", "language=eng", "-shortest", "-y", out], check=True)
    shutil.rmtree(tmp)
    music_cues = [(m, m + 4, "♪ Oh the night is long ♪") for m in range(music[0], music[1] - 4, 8)]
    return script, music_cues


def srt(cues):
    from app.subs import Cue, dump_srt
    return dump_srt([Cue(s, e, t) for s, e, t in cues])


def fake_whisper(script, state, word_error=0.08, jitter=0.08, seed=3):
    """Pretend Whisper: words of the true script inside the clip, with timing jitter and some wrong words."""
    from app.asr import Transcript, Word
    rnd = random.Random(seed)

    def transcribe(samples, lang):
        t0 = state["t0"]
        t1 = t0 + samples.size / SR
        words = []
        for s, e, text in script:
            if e < t0 or s > t1:
                continue
            ws = text.rstrip(".").split()
            step = (e - s) / len(ws)
            for k, w in enumerate(ws):
                ws_ = s + k * step + rnd.uniform(-jitter, jitter)
                if not (t0 <= ws_ < t1):
                    continue
                if rnd.random() < word_error:
                    w = rnd.choice(["uh", "the", "and", "fog", "plane"])
                words.append(Word(ws_ - t0, ws_ - t0 + step * 0.9, " " + w, 0.9))
        segs = [(0, t1 - t0, " ".join(w.text for w in words), 0.05 if words else 0.95)]
        return Transcript(words, segs, "en", 0.99)
    return transcribe


def pgs(cues, path, w=1920, h=1080):
    """Write a Blu-ray PGS (.sup) subtitle stream: a bar for each cue, cleared at its end."""
    import struct

    def seg(pts, kind, data):
        t = int(round(pts * 90000))
        return b"PG" + struct.pack(">IIBH", t, t, kind, len(data)) + data

    ow, oh = 400, 40
    line = bytes([0, 0xC0 | (ow >> 8), ow & 0xFF, 1, 0, 0])      # ow pixels of colour 1, end of line
    rle = line * oh
    out = bytearray()
    for n, (s, e, _t) in enumerate(cues):
        x, y = (w - ow) // 2, h - 120
        pcs = struct.pack(">HHBHBBBB", w, h, 0x10, n * 2, 0x80, 0, 0, 1) + struct.pack(">HBBHH", 0, 0, 0, x, y)
        wds = struct.pack(">BBHHHH", 1, 0, x, y, ow, oh)
        pds = struct.pack(">BB", 0, 0) + bytes([1, 235, 128, 128, 255])
        ods = struct.pack(">HBB", 0, 0, 0xC0) + (len(rle) + 4).to_bytes(3, "big") + struct.pack(">HH", ow, oh) + rle
        out += seg(s, 0x16, pcs) + seg(s, 0x17, wds) + seg(s, 0x14, pds) + seg(s, 0x15, ods) + seg(s, 0x80, b"")
        clear = struct.pack(">HHBHBBBB", w, h, 0x10, n * 2 + 1, 0x00, 0, 0, 0)
        out += seg(e, 0x16, clear) + seg(e, 0x17, wds) + seg(e, 0x80, b"")
    with open(path, "wb") as f:
        f.write(out)
