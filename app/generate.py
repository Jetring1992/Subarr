"""Make a complete subtitle from the audio with Whisper, split into readable lines."""
import logging
import re

from . import align, asr, languages, settings, vocab
from .subs import Cue, Subtitle

log = logging.getLogger("subarr.generate")

# things Whisper likes to "hear" in silence or music
HALLUCINATIONS = re.compile(r"(?i)^\W*(thanks? (you )?for watching|subtitles? (by|from)|please subscribe|"
                            r"like and subscribe|amara\.org|transcribed by|♪+|\.+)\W*$")
SENTENCE_END = re.compile(r"[.!?…。！？]$")


class GenerateError(Exception):
    pass


def plan(audio_lang, target):
    """(whisper_language, task) for turning audio in audio_lang into subtitles in target."""
    tw = languages.whisper_code(target)
    if not audio_lang or audio_lang == target:
        return (tw if audio_lang else None), "transcribe"
    if target == "eng":
        return languages.whisper_code(audio_lang), "translate"
    raise GenerateError(f"The audio is {languages.name(audio_lang)}. Whisper can only translate into English, "
                        f"so it can't make {languages.name(target)} subtitles from it.")


def build_cues(words, max_chars=42, max_dur=6.0, gap=0.7, min_dur=1.0):
    """Group timed words into subtitle cues of at most two balanced lines."""
    cues, cur = [], []

    def flush():
        if not cur:
            return
        text = "".join(w.text for w in cur).strip()
        text = re.sub(r"\s+", " ", text)
        if text and not HALLUCINATIONS.match(text):
            cues.append(Cue(cur[0].start, cur[-1].end, wrap(text, max_chars)))
        cur.clear()

    for w in words:
        if w.prob < 0.1 or not w.text.strip():
            continue
        if cur:
            text_len = len("".join(x.text for x in cur).strip()) + len(w.text)
            joined = re.sub(r"\s+", " ", ("".join(x.text for x in cur) + w.text).strip())
            too_wide = text_len > max_chars and max(map(len, wrap(joined, max_chars).split("\n"))) > max_chars
            if (w.start - cur[-1].end >= gap or w.end - cur[0].start > max_dur or text_len > 2 * max_chars - 6 or
                    too_wide or (SENTENCE_END.search(cur[-1].text.strip()) and text_len > max_chars * 0.6)):
                flush()
        cur.append(w)
    flush()
    # drop runaway repetition (the same line 3+ times in a row is a Whisper loop)
    out = []
    for c in cues:
        if len(out) >= 2 and c.text == out[-1].text == out[-2].text:
            continue
        out.append(c)
    # readable timing: linger a little, at least min_dur, never overlap the next line
    for i, c in enumerate(out):
        nxt = out[i + 1].start if i + 1 < len(out) else c.end + 10
        c.end = min(max(c.end + 0.2, c.start + min_dur), nxt - 0.05)
        c.end = max(c.end, c.start + 0.3)
    return out


def wrap(text, max_chars):
    if len(text) <= max_chars:
        return text
    words = text.split()
    best, best_score = text, None
    for i in range(1, len(words)):
        a, b = " ".join(words[:i]), " ".join(words[i:])
        score = max(len(a), len(b)) + (0 if re.search(r"[,.!?;:]$", a) else 4)
        if max(len(a), len(b)) > max_chars:
            score += 1000  # only if no split fits
        if best_score is None or score < best_score:
            best, best_score = a + "\n" + b, score
    return best


def generate(samples, audio_lang, target, model=None, transcribe=None, hotwords=None, old=None, names=None):
    """Returns (Subtitle, info dict).

    hotwords: names and terms Whisper should spell this way. old: the subtitle being replaced; if its lines
    match what's said (same episode, just badly timed), its own lines are kept and re-timed instead."""
    model = model or asr.generate_model()
    lang, task = plan(audio_lang, target)
    run = transcribe or asr.backend.transcribe
    tr = run(samples, model, language=lang, task=task, full=True, hotwords=hotwords)
    if not audio_lang:
        heard = languages.canonical(tr.language)
        if heard and heard != target:
            if target != "eng":
                raise GenerateError(f"The audio sounds like {languages.name(heard)}; Whisper can only translate "
                                    "into English.")
            tr = run(samples, model, language=tr.language, task="translate", full=True, hotwords=hotwords)
            task = "translate"
    if old is not None:
        aligned, share = align.realign(old, tr.words)
        if aligned is not None:
            return aligned, {"task": task, "heard": tr.language, "lines": len(aligned.cues), "model": model,
                             "realigned": True, "matched": share}
    cues = build_cues(tr.words, int(settings.get("max_line_chars") or 42))
    for c in cues:   # Whisper sometimes writes names in lower case: capitalise the ones the show is known to use
        c.text = vocab.fix_case(c.text, names or {})
    if len(cues) < 5:
        raise GenerateError("Whisper heard almost no speech in this file.")
    return Subtitle("srt", cues), {"task": task, "heard": tr.language, "lines": len(cues), "model": model}
