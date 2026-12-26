"""Line-by-line fine-tuning: once a subtitle's overall timing is right, move each line onto the moment speech
actually starts and stops.

Re-timing shifts a whole file (or each part after a cut) by one amount, and Whisper's word times are often a
little early or late, so single lines can still pop up a beat early or hang on after the speaker stops. Here
each line's start is moved to the nearest start of speech (after a pause) and its end to the nearest end of
speech, within half a second, without overlapping its neighbours or becoming too short to read. Words, order
and styling never change. The result is kept only if lines and speech overlap better than before.
"""
import bisect

from . import subs

MAX_SHIFT = 0.5      # never move a line edge further than this
MIN_DUR = 0.8        # never leave a line on screen shorter than this (or than it was, if it was shorter)
GAP = 0.04           # keep this much between neighbouring lines
TAIL = 0.25          # let a line stay up this long after speech ends, as subtitles usually do


def _skip(cue, fmt):
    """Signs, songs, notes and sound descriptions aren't speech: leave their timing alone."""
    if fmt == "ass" and (subs.SIGN_STYLE.search(cue.extra.get("style", "")) or subs.TYPESET.search(cue.text)):
        return True
    plain = cue.plain.strip()
    return (not plain or "♪" in plain or subs.KARAOKE.search(cue.text) is not None
            or (plain.startswith(("[", "(")) and plain.endswith(("]", ")"))))


def score(cues, speech, start=None, end=None):
    """How well lines and speech line up: time both agree on, divided by time either covers (0..1)."""
    def union(iv):
        out = []
        for a, b in sorted(iv):
            if out and a <= out[-1][1]:
                out[-1][1] = max(out[-1][1], b)
            else:
                out.append([a, b])
        return out
    lo = start if start is not None else min([c.start for c in cues] + [s for s, _ in speech] or [0])
    hi = end if end is not None else max([c.end for c in cues] + [e for _, e in speech] or [0])
    a = union([(max(c.start, lo), min(c.end, hi)) for c in cues if c.end > lo and c.start < hi])
    b = union([(max(s, lo), min(e, hi)) for s, e in speech if e > lo and s < hi])
    inter = 0.0
    i = j = 0
    while i < len(a) and j < len(b):
        inter += max(0.0, min(a[i][1], b[j][1]) - max(a[i][0], b[j][0]))
        if a[i][1] < b[j][1]:
            i += 1
        else:
            j += 1
    total = sum(y - x for x, y in a) + sum(y - x for x, y in b) - inter
    return inter / total if total > 0 else 0.0


def refine(sub, speech, max_shift=MAX_SHIFT):
    """A copy of sub with each speech line moved onto the speech around it, and stats.

    speech: [(start, end)] seconds where someone is talking (from voice detection over the whole file).
    Returns (new_sub or None if nothing improved, {"moved", "lines", "median_shift", "before", "after"})."""
    speech = sorted((float(s), float(e)) for s, e in speech if e > s)
    if not speech or not sub.cues:
        return None, {"moved": 0, "lines": len(sub.cues)}
    starts = [s for s, _ in speech]
    ends = [e for _, e in speech]
    new = sub.copy()
    cues = new.cues
    talk = sorted((i for i, c in enumerate(cues) if not _skip(c, sub.fmt)), key=lambda i: cues[i].start)
    shifts, moved = [], 0
    for pos, i in enumerate(talk):
        c = cues[i]
        prev = cues[talk[pos - 1]] if pos > 0 else None
        nxt = cues[talk[pos + 1]] if pos + 1 < len(talk) else None
        # neighbours only limit a line they didn't already overlap (two people talking at once stay as they are)
        prev_end = prev.end + GAP if prev is not None and prev.end <= c.start else float("-inf")
        next_start = nxt.start - GAP if nxt is not None and nxt.start >= c.end else float("inf")
        old_s, old_e = c.start, c.end
        min_dur = min(MIN_DUR, old_e - old_s)
        # start: the nearest start of speech within reach
        k = bisect.bisect_left(starts, old_s)
        cands = [starts[x] for x in (k - 1, k) if 0 <= x < len(starts) and abs(starts[x] - old_s) <= max_shift]
        new_s = min(cands, key=lambda t: abs(t - old_s)) if cands else old_s
        new_s = max(new_s, prev_end, 0.0)
        # end: the nearest end of speech within reach, plus a short tail
        k = bisect.bisect_left(ends, old_e)
        cands = [ends[x] for x in (k - 1, k) if 0 <= x < len(ends) and abs(ends[x] + TAIL - old_e) <= max_shift]
        new_e = min(cands, key=lambda t: abs(t + TAIL - old_e)) + TAIL if cands else old_e
        new_e = min(new_e, next_start)
        if new_e - new_s < min_dur:            # too short to read: keep the start, give back time at the end
            new_e = min(new_s + min_dur, next_start, max(old_e, new_s + min_dur))
        if new_e - new_s < min_dur or new_s >= new_e:
            continue
        if abs(new_s - old_s) < 0.03 and abs(new_e - old_e) < 0.03:
            continue
        # only if this line and the speech around it agree better than before
        lo, hi = min(old_s, new_s) - 1.0, max(old_e, new_e) + 1.0
        before = score([_iv(old_s, old_e)], speech, lo, hi)
        after = score([_iv(new_s, new_e)], speech, lo, hi)
        if after < before:
            continue
        shifts.append(abs(new_s - old_s))
        c.start, c.end = round(new_s, 3), round(new_e, 3)
        moved += 1
    stats = {"moved": moved, "lines": len(cues),
             "median_shift": round(sorted(shifts)[len(shifts) // 2], 2) if shifts else 0.0}
    if not moved:
        return None, stats
    stats["before"] = round(score(sub.cues, speech), 3)
    stats["after"] = round(score(cues, speech), 3)
    if stats["after"] < stats["before"]:
        return None, stats
    return new, stats


class _iv:
    __slots__ = ("start", "end")

    def __init__(self, s, e):
        self.start, self.end = s, e
