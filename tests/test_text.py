"""Names for Whisper, and re-timing a subtitle's own lines to the audio.  Run: python -m tests.test_text"""
import os
import random
import sys
import tempfile

os.environ.setdefault("SUBARR_CONFIG", tempfile.mkdtemp(prefix="subarr-text-test-"))

from app import align, subs, vocab  # noqa: E402
from app.asr import Word  # noqa: E402
from tests import fixtures  # noqa: E402

ok = True


def check(cond, msg):
    global ok
    print(("PASS " if cond else "FAIL ") + msg)
    ok = ok and bool(cond)


# ---- names from an old subtitle
old = subs.parse("""1
00:00:01,000 --> 00:00:03,000
Hiro! Where is Claire Bennet?

2
00:00:04,000 --> 00:00:06,000
I told Hiro about the McKay files.

3
00:00:07,000 --> 00:00:09,000
- Odessa is gone.
- Then we go to Odessa.

4
00:00:10,000 --> 00:00:12,000
Claire, the Company knows. Tell Mr. Bennet.

5
00:00:13,000 --> 00:00:15,000
WHAT ARE YOU DOING? The Company is here.
""")
names = vocab.from_subtitle(old)
check({"Hiro", "Claire", "Bennet", "Odessa", "Company", "McKay"} <= set(names), f"names found: {names}")
check(not {"Where", "Then", "Tell", "WHAT", "The", "Mr"} & set(names), "sentence-start words and shouting left out")
check(vocab.hotwords(["Hiro"], ["hiro", "Claire"], ["Heroes"]) == "Hiro, Claire, Heroes", "hints combined, no duplicates")

# ---- re-time a subtitle whose words are right but timing is a mess (no shift/stretch fixes it)
script, _ = fixtures_script = (None, None)
rnd = random.Random(5)
lines = fixtures.sentences(220, 3)
t, script = 3.0, []
for x in lines:
    d = 1.2 + len(x) * 0.045
    script.append((t, t + d, x))
    t += d + rnd.choice([0.4, 0.8, 1.5, 3.0])
# timing that wanders (a different offset every few lines, up and down: no shift or stretch fits), lines in order
messy, off = [], 0.0
for k, (s, e, x) in enumerate(script):
    if k % 7 == 0:
        off = rnd.uniform(-3, 3)
    messy.append((s + off + rnd.uniform(-.3, .3), e + off + 0.3, x))
messy += [(400.0, 404.0, "♪ la la la ♪"), (100.0, 103.0, "[door slams]")]
sub = subs.parse(fixtures.srt(sorted(messy)))
words = []
for s, e, x in script:
    ws = x.rstrip(".").split()
    step = (e - s) / len(ws)
    for k, w in enumerate(ws):
        if rnd.random() < 0.08:
            w = rnd.choice(["uh", "fog", "plane"])        # Whisper gets some words wrong
        words.append(Word(s + k * step + rnd.uniform(-.05, .05), s + (k + .9) * step, " " + w))
new, share = align.realign(sub, words)
check(new is not None and share > 0.9, f"old lines matched to the audio: {share:.0%}")
truth = {x: s for s, e, x in script}
errs = sorted(abs(c.start - truth[c.text]) for c in new.cues if c.text in truth)
check(errs[int(len(errs) * 0.95)] < 0.35, f"95% of lines within 0.35s (median {errs[len(errs) // 2]:.3f}s, "
      f"worst {errs[-1]:.2f}s)")
kept = [c.text for c in new.cues if c.text in ("♪ la la la ♪", "[door slams]")]
check(len(kept) == 2, f"song and sound lines kept: {kept}")
starts = [c.start for c in sorted(new.cues, key=lambda c: c.start) if c.text in truth]
check(all(c.end > c.start for c in new.cues), "every line has a positive duration")

# a subtitle for another episode doesn't get "re-timed" onto this one
other = subs.parse(fixtures.srt([(s, e, x) for s, e, x in
                                 zip([a for a, _, _ in script], [b for _, b, _ in script], fixtures.sentences(220, 77))]))
none, share2 = align.realign(other, words)
check(none is None, f"another episode's subtitle is refused ({share2:.0%} matched)")

# ASS codes left in SRT text (\h shown as text by players) are cleaned when Subarr writes a file
from app import subs  # noqa: E402
raw = ("1\n00:00:01,000 --> 00:00:03,000\nI'm\\hgoing\\hhome.\\NRight\\h\\hnow.\n\n"
       "2\n00:00:04,000 --> 00:00:05,000\n{\\an8}{\\i1}Top line{\\i0}{\\fs20}\n")
out = subs.parse(raw, "srt").dumps()
check("\\h" not in out and "I'm going home.\nRight now." in out, "\\h and \\N become a space and a line break")
check("{\\an8}<i>Top line</i>" in out and "fs20" not in out, f"italics kept as <i>, top placement kept, other codes gone: {out!r}")

# names Whisper wrote in lower case are capitalised from what the show's subtitles use
from app import vocab  # noqa: E402
cm = vocab.case_map(["Stan", "Francine", "Bill", "Stan Smith"], allow_ambiguous=[])
check(vocab.fix_case("stan, where's francine? i'm late.", cm) == "Stan, where's Francine? I'm late.", "names and I capitalised")
check(vocab.fix_case("roger's here. stan's car.", vocab.case_map(["Roger", "Stan"])) == "Roger's here. Stan's car.",
      "possessives too")
check(vocab.fix_case("pay the bill, stan smith", cm) == "pay the bill, Stan Smith", "everyday words left alone; full names fixed")
check(vocab.fix_case("pay the bill", vocab.case_map(["Bill"], allow_ambiguous=["Bill"])) == "pay the Bill",
      "an ambiguous name is used only when you list it yourself")
check(vocab.fix_case("standing by the stand", cm) == "standing by the stand", "no partial words")

# line-by-line fine-tuning onto speech
from app import refine  # noqa: E402
t = ("1\n00:00:01,300 --> 00:00:02,400\nHello there.\n\n2\n00:00:04,350 --> 00:00:06,700\nHow are you?\n\n"
     "3\n00:00:08,000 --> 00:00:09,200\n[door slams]\n")
new, st = refine.refine(subs.parse(t, "srt"), [(1.0, 2.5), (4.0, 6.0), (8.0, 9.0)])
c = new.cues if new else []
check(new is not None and abs(c[0].start - 1.0) < .01 and abs(c[1].start - 4.0) < .01 and st["after"] > st["before"],
      f"lines moved onto the speech starts -> {[(x.start, x.end) for x in c]}")
check(c and c[2].start == 8.0 and c[2].end == 9.2, "sound descriptions are left alone")
check(all(c[i].end <= c[i + 1].start for i in range(len(c) - 1)), "lines never run into each other")
far = refine.refine(subs.parse("1\n00:00:03,000 --> 00:00:04,000\nHi.\n", "srt"), [(1.0, 2.0)])[0]
check(far is None, "no speech within half a second: the line stays")
two = ("1\n00:00:01,000 --> 00:00:03,000\nA\n\n2\n00:00:02,000 --> 00:00:04,000\nB\n")
nb = refine.refine(subs.parse(two, "srt"), [(1.2, 3.8)])[0]
check(nb is None or nb.cues[1].start <= 2.5, "overlapping speakers are not pushed apart")

print("ALL PASSED" if ok else "SOME TESTS FAILED")
sys.exit(0 if ok else 1)
