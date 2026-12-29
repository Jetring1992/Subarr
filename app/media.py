"""ffprobe/ffmpeg helpers: what's in a file, where its subtitles are, and pulling audio out for Whisper."""
import json
import logging
import os
import re
import subprocess
import tempfile

import numpy as np

from . import languages

log = logging.getLogger("subarr.media")

SUB_EXTS = (".srt", ".ass", ".ssa", ".vtt")
TEXT_CODECS = {"subrip", "srt", "ass", "ssa", "webvtt", "mov_text", "text"}
IMAGE_CODECS = {"hdmv_pgs_subtitle", "dvd_subtitle", "dvb_subtitle", "xsub", "pgssub", "vobsub"}
SDH_WORDS = re.compile(r"\b(sdh|cc|hi|hoh|hearing|deaf|closed caption)")
FLAG_WORDS = {"forced": "forced", "foreign": "forced", "sdh": "sdh", "hi": "sdh", "cc": "sdh", "default": "default"}
TMP_DIR = os.environ.get("SUBARR_TMP") or None
SR = 16000


def run(cmd, timeout=600):
    return subprocess.run(cmd, capture_output=True, timeout=timeout, check=False)


# ------------------------------------------------------------------ probing

def probe(path):
    """{'duration': s, 'audio': [...], 'subs': [...]} or None if the file can't be read."""
    if not path or not os.path.isfile(path):
        return None
    try:
        out = run(["ffprobe", "-v", "error", "-show_entries",
                   "format=duration:stream=index,codec_type,codec_name:stream_tags=language,title:"
                   "stream_disposition=default,forced,hearing_impaired",
                   "-of", "json", path], timeout=120)
        data = json.loads(out.stdout or b"{}")
    except (OSError, subprocess.TimeoutExpired, ValueError) as e:
        log.warning("ffprobe failed for %s: %s", path, e)
        return None
    res = {"duration": float((data.get("format") or {}).get("duration") or 0), "audio": [], "subs": []}
    na = ns = 0
    for s in data.get("streams", []):
        tags = s.get("tags") or {}
        disp = s.get("disposition") or {}
        title = tags.get("title") or tags.get("TITLE") or ""
        lang = languages.canonical(tags.get("language") or tags.get("LANGUAGE") or "")
        if not languages.known(lang) and title:
            for word in re.split(r"[\s\-_()\[\].]+", title.lower()):
                if languages.known(word):
                    lang = languages.canonical(word)
                    break
        rec = {"index": s.get("index"), "lang": lang if languages.known(lang) else "", "title": title,
               "codec": s.get("codec_name") or "", "default": bool(disp.get("default"))}
        if s.get("codec_type") == "audio":
            rec["n"] = na
            na += 1
            res["audio"].append(rec)
        elif s.get("codec_type") == "subtitle":
            rec["n"] = ns
            ns += 1
            low = title.lower()
            rec["forced"] = bool(disp.get("forced")) or "forced" in low or "signs" in low
            rec["sdh"] = bool(disp.get("hearing_impaired")) or bool(SDH_WORDS.search(low))
            rec["text"] = rec["codec"] in TEXT_CODECS
            res["subs"].append(rec)
    return res


def sidecars(video_path):
    """Subtitle files next to the video: [{'path', 'lang', 'forced', 'sdh', 'fmt'}]."""
    folder, name = os.path.split(video_path)
    stem = os.path.splitext(name)[0]
    out = []
    try:
        entries = os.listdir(folder or ".")
    except OSError:
        return out
    for f in entries:
        low = f.lower()
        if not low.endswith(SUB_EXTS) or not f.startswith(stem):
            continue
        rest = f[len(stem):]
        if rest and rest[0] not in "._ -":
            continue  # "Show S01E01.srt" must not claim "Show S01E010.srt"
        tokens = [t for t in re.split(r"[._ \-]+", os.path.splitext(rest)[0].lower()) if t]
        lang, flags = "", set()
        for t in tokens:
            if t in FLAG_WORDS:
                flags.add(FLAG_WORDS[t])
            elif not lang and languages.known(t) and len(t) >= 2:
                lang = languages.canonical(t)
        out.append({"path": os.path.join(folder, f), "lang": lang, "forced": "forced" in flags,
                    "sdh": "sdh" in flags, "fmt": os.path.splitext(low)[1].lstrip("."),
                    "tags": tokens})
    return out


# ------------------------------------------------------------------ audio

def _read_wav(path):
    import wave
    with wave.open(path, "rb") as w:
        frames = w.readframes(w.getnframes())
    return np.frombuffer(frames, dtype=np.int16).astype(np.float32) / 32768.0


def audio(path, audio_n=0, start=None, length=None):
    """Mono 16 kHz float32 samples of one audio track (all of it, or a clip). Empty array on failure.

    Decoded with ffmpeg so faster-whisper never needs PyAV (newer PyAV releases broke its decoder)."""
    with tempfile.TemporaryDirectory(dir=TMP_DIR) as tmp:
        wav = os.path.join(tmp, "a.wav")
        cmd = ["ffmpeg", "-nostdin", "-v", "error"]
        if start is not None:
            cmd += ["-ss", f"{max(0.0, start):.3f}"]
        if length is not None:
            cmd += ["-t", f"{length:.3f}"]
        cmd += ["-i", path, "-map", f"0:a:{audio_n}", "-vn", "-ac", "1", "-ar", str(SR), "-y", wav]
        try:
            r = run(cmd, timeout=1800)
        except subprocess.TimeoutExpired:
            return np.zeros(0, dtype=np.float32)
        if r.returncode != 0 or not os.path.isfile(wav):
            log.warning("audio extract failed (%s): %s", path, r.stderr.decode(errors="replace")[-300:])
            return np.zeros(0, dtype=np.float32)
        return _read_wav(wav)


class AudioFile:
    """A whole audio track decoded to a temporary raw file (16 kHz mono float32) and opened as a memory map.

    A full episode is ~85 MB as samples and a two-hour film ~460 MB. Holding that in Subarr's own memory (and
    copying it to Whisper) made it grow and stay big; a file on disk is shared by both processes and is
    released as soon as the job is done. Use as a context manager; .samples behaves like the array."""

    def __init__(self, path, audio_n=0):
        self.tmp = tempfile.mkdtemp(dir=TMP_DIR)
        self.path = os.path.join(self.tmp, "a.f32")
        self.samples = np.zeros(0, dtype=np.float32)
        try:
            r = run(["ffmpeg", "-nostdin", "-v", "error", "-i", path, "-map", f"0:a:{audio_n}", "-vn", "-ac", "1",
                     "-ar", str(SR), "-f", "f32le", "-acodec", "pcm_f32le", "-y", self.path], timeout=1800)
            if r.returncode == 0 and os.path.getsize(self.path) >= 4:
                self.samples = np.memmap(self.path, dtype=np.float32, mode="r")
            else:
                log.warning("audio extract failed (%s): %s", path, r.stderr.decode(errors="replace")[-300:])
        except (subprocess.TimeoutExpired, OSError) as e:
            log.warning("audio extract failed (%s): %s", path, e)

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()

    def close(self):
        self.samples = np.zeros(0, dtype=np.float32)
        import shutil
        shutil.rmtree(self.tmp, ignore_errors=True)


# ------------------------------------------------------------------ embedded subtitles

def extract_sub(path, sub_n, fmt):
    """Text of an embedded text subtitle track, converted to fmt ('srt' or 'ass'). None on failure."""
    with tempfile.TemporaryDirectory(dir=TMP_DIR) as tmp:
        out = os.path.join(tmp, "s." + fmt)
        r = run(["ffmpeg", "-nostdin", "-v", "error", "-i", path, "-map", f"0:s:{sub_n}", "-y", out], timeout=600)
        if r.returncode != 0 or not os.path.isfile(out):
            log.warning("subtitle extract failed (%s s:%s): %s", path, sub_n, r.stderr.decode(errors="replace")[-300:])
            return None
        with open(out, "rb") as f:
            return f.read()


def picture_timings(path, sub_n):
    """When each picture of a PGS/VobSub track is shown: [(start, end)]. No OCR: only packet times.

    PGS shows a picture in one packet and clears it with a small "empty" packet; VobSub packets usually carry
    their own duration."""
    try:
        out = run(["ffprobe", "-v", "error", "-select_streams", f"s:{sub_n}", "-show_entries",
                   "packet=pts_time,duration_time,size", "-of", "json", path], timeout=600)
        pk = json.loads(out.stdout or b"{}").get("packets", [])
    except (OSError, subprocess.TimeoutExpired, ValueError):
        return []
    sets = {}
    for p in pk:
        try:
            t = round(float(p["pts_time"]), 3)
            d, size = float(p.get("duration_time") or 0), int(p.get("size") or 0)
        except (KeyError, TypeError, ValueError):
            continue
        # some muxers store each PGS segment as its own packet: put a display set back together
        prev = sets.get(t, (0.0, 0))
        sets[t] = (max(prev[0], d), prev[1] + size)
    rows = sorted((t, d, size) for t, (d, size) in sets.items())
    cues = []
    for i, (t, dur, size) in enumerate(rows):
        if size < 100:
            continue  # a "clear the screen" packet
        end = t + dur if dur > 0 else (rows[i + 1][0] if i + 1 < len(rows) else t + 3)
        if 0.2 <= end - t <= 15:
            cues.append((t, end))
    return cues


def remove_sub_track(path, sub_n, dest):
    """Remux path into dest without subtitle track(s) sub_n (one number or a list). Nothing is re-encoded."""
    drop = []
    for n in ([sub_n] if isinstance(sub_n, int) else sub_n):
        drop += ["-map", f"-0:s:{int(n)}"]
    r = run(["ffmpeg", "-nostdin", "-v", "error", "-i", path, "-map", "0", *drop,
             "-c", "copy", "-map_metadata", "0", "-map_chapters", "0", "-y", dest], timeout=7200)
    if r.returncode != 0:
        raise RuntimeError(r.stderr.decode(errors="replace")[-400:])
