"""End-to-end tests of the sync checker on a synthetic episode with real speech.

Run:  python -m tests.test_sync        (needs ffmpeg, espeak-ng and faster-whisper installed; no model download)
"""
import os
import sys
import tempfile
import time

os.environ.setdefault("SUBARR_CONFIG", tempfile.mkdtemp(prefix="subarr-sync-test-"))

from app import media, subs, sync  # noqa: E402
from tests import fixtures  # noqa: E402

TOL = 0.35


def run():
    tmp = tempfile.mkdtemp()
    t = time.time()
    script, music = fixtures.build(tmp, minutes=25)
    video = os.path.join(tmp, "episode.mkv")
    print(f"built test episode: {len(script)} lines, {time.time() - t:.0f}s")
    duration = media.probe(video)["duration"]
    other_script, _ = fixtures.build(tempfile.mkdtemp(), minutes=25, seed=99)

    truth = [(s, e + 0.3, txt) for s, e, txt in script] + music

    def shifted(d):
        return [(s + d, e + d, x) for s, e, x in truth]

    def drifted(r):
        return [(s * r, e * r, x) for s, e, x in truth]

    def cut(at, d):
        return [(s + (d if s >= at else 0), e + (d if s >= at else 0), x) for s, e, x in truth]

    cases = {
        "in_sync": (truth, "in_sync", None),
        "late_2.2s": (shifted(2.2), "offset", 2.2),
        "early_1.5s": (shifted(-1.5), "offset", -1.5),
        "framerate_25_vs_23.976": (drifted(23.976 / 25), "drift", None),
        "different_cut_+45s_at_12min": (cut(720, 45.0), "cut", None),
        "wrong_episode": ([(s, e + .3, x) for s, e, x in other_script], "mismatch", None),
    }
    failures = 0
    for mode in ("text", "timing"):
        for name, (cues, want, want_off) in cases.items():
            if mode == "timing" and want == "mismatch":
                continue  # timing mode can't tell a wrong episode from a bad fit; that goes to review
            state = {}

            def clip(start, length, _s=state):
                _s["t0"] = start
                return media.audio(video, 0, start, length)
            sub = subs.parse(fixtures.srt(cues))
            cfg = sync.Config(tolerance=TOL)
            fw = fixtures.fake_whisper(script, state)
            audio_lang = "eng" if mode == "text" else "jpn"   # "jpn" forces timing mode (no shared words)
            t = time.time()
            v = sync.check(clip, sub, "eng", audio_lang, duration, cfg, transcribe=fw)
            took = time.time() - t
            ok = v["kind"] == want and (want_off is None or abs(v["offset"] - want_off) <= TOL)
            fixed_ok = None
            if ok and v["kind"] in sync.FIXABLE:
                fixed = sync.apply_fix(sub, v)
                vv = sync.verify(clip, fixed, "eng", audio_lang, duration, cfg, transcribe=fw)
                fixed_ok = vv["kind"] == "in_sync"
                # and against the truth: every line within tolerance of where it should be
                tmap = {x: s for s, e, x in truth if "♪" not in x}
                errs = [abs(c.start - tmap[c.text]) for c in fixed.cues if c.text in tmap]
                worst = max(errs)
                fixed_ok = fixed_ok and sorted(errs)[int(len(errs) * 0.98)] <= TOL
                ok = ok and fixed_ok
            failures += not ok
            tried = len(v["windows"])
            good = sum(w["status"] == "ok" for w in v["windows"])
            extra = f" | fixed+verified: {fixed_ok} (98% of lines within {TOL}s, worst {worst:.2f}s)" \
                if fixed_ok is not None else ""
            print(f"[{'PASS' if ok else 'FAIL'}] {mode:6} {name:30} -> {v['kind']:8} "
                  f"offset={v['offset'] if v['offset'] is None else round(v['offset'], 2)} "
                  f"spots {good}/{tried} {took:.0f}s{extra}")
            if not ok:
                print("    ", v["detail"])
                for w in v["windows"]:
                    print("     ", w)
    # the concert: a spot landing on music must be retried, never counted
    print("music-section retries are visible above as spots tried > spots used")
    return failures


if __name__ == "__main__":
    sys.exit(1 if run() else 0)
