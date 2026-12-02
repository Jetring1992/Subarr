"""Whole-app test: fake Sonarr, a synthetic show on disk, the real engine and web UI.

Run:  python -m tests.test_app
Whisper is simulated from the known script (no model download); ffmpeg, voice detection and file handling are real.
"""
import os
import shutil
import sys
import tempfile
import threading
import time

CFG = tempfile.mkdtemp(prefix="subarr-test-")
os.environ["SUBARR_CONFIG"] = CFG
os.environ["SUBARR_NO_WORKER"] = "1"

import uvicorn  # noqa: E402
from fastapi import FastAPI  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from tests import fixtures  # noqa: E402

ok = True


def check(cond, msg):
    global ok
    print(("PASS " if cond else "FAIL ") + msg)
    ok = ok and bool(cond)


# ------------------------------------------------------------------ media on disk
MEDIA = tempfile.mkdtemp(prefix="subarr-media-")
SHOW = os.path.join(MEDIA, "tv", "Test Show", "Season 01")
os.makedirs(SHOW)
build = tempfile.mkdtemp()
script, music = fixtures.build(build, minutes=12, music=(400, 460))
other, _ = fixtures.build(tempfile.mkdtemp(), minutes=12, seed=7, music=(400, 460))
truth = [(s, e + 0.3, t) for s, e, t in script] + music
eps = {}
for n in range(1, 5):
    p = os.path.join(SHOW, f"Test Show - S01E0{n}.mkv")
    shutil.copy(os.path.join(build, "episode.mkv"), p)
    eps[n] = p
stem = {n: os.path.splitext(p)[0] for n, p in eps.items()}
with open(stem[1] + ".en.srt", "w") as f:
    f.write(fixtures.srt(truth))                                            # in sync
with open(stem[2] + ".en.srt", "w") as f:
    f.write(fixtures.srt([(s + 2.2, e + 2.2, t) for s, e, t in truth]))     # 2.2 s late
# E03: no subtitle at all
with open(stem[4] + ".srt", "w") as f:                                      # untagged, wrong episode
    f.write(fixtures.srt([(s, e + .3, t) for s, e, t in other]))
ORIG2 = open(stem[2] + ".en.srt").read()
# E05: subtitle embedded in the video, 1.5 s early
import subprocess  # noqa: E402
emb = os.path.join(build, "emb.srt")
with open(emb, "w") as f:
    f.write(fixtures.srt([(s - 1.5, e - 1.5, t) for s, e, t in truth if s > 2]))
eps[5] = os.path.join(SHOW, "Test Show - S01E05.mkv")
subprocess.run(["ffmpeg", "-v", "error", "-i", os.path.join(build, "episode.mkv"), "-i", emb, "-map", "0", "-map", "1",
                "-c", "copy", "-metadata:s:s:0", "language=eng", "-y", eps[5]], check=True)
stem[5] = os.path.splitext(eps[5])[0]
# E06/E07: Blu-ray picture subtitles (PGS): in sync / 3 s late
for n, d in ((6, 0.0), (7, 3.0)):
    ps = os.path.join(build, f"pic{n}.sup")
    fixtures.pgs([(s + d, e + d, t) for s, e, t in truth if "♪" not in t], ps)
    eps[n] = os.path.join(SHOW, f"Test Show - S01E0{n}.mkv")
    subprocess.run(["ffmpeg", "-v", "error", "-copyts", "-i", os.path.join(build, "episode.mkv"), "-i", ps, "-map", "0",
                    "-map", "1", "-c", "copy", "-metadata:s:s:0", "language=eng", "-y", eps[n]], check=True)
    stem[n] = os.path.splitext(eps[n])[0]

# ------------------------------------------------------------------ fake Sonarr
mock = FastAPI()
SERIES = [{"id": 1, "title": "Test Show", "sortTitle": "test show", "year": 2024, "path": "/tv/Test Show",
           "overview": "A show made of espeak.", "network": "Robot TV", "images": [],
           "statistics": {"episodeFileCount": 4}}]


@mock.get("/api/v3/system/status")
def m_status():
    return {"version": "4.0.0-test"}


@mock.get("/api/v3/series")
def m_series():
    return SERIES


@mock.get("/api/v3/episode")
def m_eps(seriesId: int):
    return [{"id": 10 + n, "seriesId": 1, "seasonNumber": 1, "episodeNumber": n, "episodeFileId": 100 + n}
            for n in eps]


@mock.get("/api/v3/episodefile")
def m_files(seriesId: int):
    return [{"id": 100 + n, "seriesId": 1, "seasonNumber": 1, "size": os.path.getsize(p),
             "path": f"/tv/Test Show/Season 01/{os.path.basename(p)}",
             "mediaInfo": {"audioLanguages": "English", "subtitles": ""}} for n, p in eps.items()]


os.environ["SUBARR_SEARCH_ROOTS"] = MEDIA  # where Subarr looks for the share (normally: everything mounted)
PORT = 18990
threading.Thread(target=lambda: uvicorn.run(mock, host="127.0.0.1", port=PORT, log_level="error"), daemon=True).start()
time.sleep(1.5)

from app import asr, db, settings  # noqa: E402
from app import engine as engine_mod  # noqa: E402
from app.engine import engine  # noqa: E402
from app.main import app  # noqa: E402

# ------------------------------------------------------------------ simulated Whisper
state = {}
_clip = engine_mod.Engine.clip_fn


def clip_fn(self, local, audio_n):
    inner = _clip(self, local, audio_n)

    def f(start, length):
        state["t0"] = start
        return inner(start, length)
    return f


engine_mod.Engine.clip_fn = clip_fn
fw = fixtures.fake_whisper(script, state)


def fake_transcribe(samples, model, language=None, task="transcribe", full=False):
    if full:
        state["t0"] = 0.0
    return fw(samples, language)


asr.backend.transcribe = fake_transcribe


def drain():
    """Run queued jobs until the queues are empty (the worker thread isn't started in tests)."""
    n = 0
    while engine.queue_size() and n < 200:
        for q in (engine.urgent, engine.sync, engine.light, engine.heavy):
            if not q.empty():
                job = q.get_nowait()
                with engine.pending_lock:
                    engine.pending.discard(job)
                getattr(engine, "job_" + job[0])(*job[1:])
                n += 1
                break
    return n


def fstat(n):
    return db.q1("SELECT * FROM files WHERE app='sonarr' AND file_id=?", (100 + n,))


with TestClient(app, base_url="http://localhost") as c:
    r = c.get("/series", follow_redirects=False)
    check(r.status_code == 303 and r.headers["location"] == "/setup", "redirects to /setup before a login exists")
    c.get("/setup")
    csrf = c.cookies.get("subarr_csrf")
    r = c.post("/setup", data={"csrf": csrf, "username": "me", "password": "password123", "password2": "password123"},
               follow_redirects=False)
    check(r.status_code == 303 and db.q1("SELECT 1 FROM users"), "setup creates the login")
    H = {"X-CSRF-Token": csrf}
    # no path mapping given: Sonarr says /tv/..., the share is somewhere else; Subarr must work it out
    r = c.post("/api/settings", headers=H, json={"sonarr_url": f"http://127.0.0.1:{PORT}", "sonarr_api_key": "k"})
    check(r.status_code == 200, "settings save")
    check(c.post("/api/settings/test/sonarr", headers=H, json={}).json().get("version") == "4.0.0-test",
          "Sonarr connection test")
    check(c.post("/api/settings", headers={}, json={"dry_run": False}).status_code == 403, "API rejects missing CSRF")

    # ---- monitoring is opt-in: syncing the library checks nothing
    drain()
    check(db.q1("SELECT enabled FROM items WHERE item_id=1")["enabled"] == 0 and fstat(1) is None,
          "new shows start unmonitored; nothing is checked")
    check("Monitor this" in c.get("/item/sonarr/1").text, "item page offers Monitor this")
    drain()
    check(fstat(1) is not None and fstat(1)["status"] == "unchecked", "opening an unmonitored show lists its files, unchecked")

    # ---- schedule: outside the allowed hours, checks wait
    from datetime import datetime
    h = datetime.now().hour
    c.post("/api/settings", headers=H, json={"check_hours": f"{(h + 2) % 24}-{(h + 3) % 24}"})
    c.post("/api/files/check", headers=H, json={"app": "sonarr", "ids": [101]})   # button: runs anyway
    drain()
    check(fstat(1)["status"] != "unchecked", "Check button runs outside the schedule")
    engine.enqueue("check", "sonarr", 102)                                       # automatic: waits
    check(engine.waiting_for_schedule(), "automatic check waits for the schedule")
    check("Waiting for schedule" in c.get("/series").text, "top bar says it's waiting for the schedule")
    c.post("/api/settings", headers=H, json={"check_hours": "", "check_days": [0, 1, 2, 3, 4, 5, 6]})
    check(not engine.waiting_for_schedule(), "clearing the schedule lets it run")
    c.post("/api/items/enable", headers=H, json={"app": "sonarr", "ids": [1]})

    # ---- dry run first: report only
    t = time.time()
    drain()
    check(settings.get("path_mappings") == f"/tv={MEDIA}/tv",
          f"path mapping worked out automatically -> {settings.get('path_mappings')!r}")
    check(fstat(1)["status"] == "in_sync", f"E01 in sync -> {fstat(1)['status']}: {fstat(1)['detail']}")
    check(fstat(2)["status"] == "out_of_sync", f"E02 2.2s late found (dry run) -> {fstat(2)['detail']}")
    check(fstat(3)["status"] == "missing", "E03 has no subtitle -> missing")
    check(fstat(4)["status"] == "bad", f"E04 wrong episode -> {fstat(4)['status']}: {fstat(4)['detail']}")
    check(open(stem[2] + ".en.srt").read() == ORIG2, "dry run changed nothing on disk")
    print(f"     (dry-run pass over 4 episodes took {time.time() - t:.0f}s)")

    # ---- live
    check(fstat(5)["status"] == "out_of_sync", f"E05 embedded subtitle 1.5s early found -> {fstat(5)['detail']}")
    check(fstat(6)["status"] in ("in_sync", "trusted"), f"E06 picture subs in sync -> {fstat(6)['status']}: {fstat(6)['detail']}")
    check(fstat(7)["status"] == "bad", f"E07 picture subs 3s late caught -> {fstat(7)['status']}: {fstat(7)['detail']}")
    c.post("/api/settings", headers=H, json={"dry_run": False, "auto_generate_missing": True,
                                              "remove_bad_embedded": True})
    for n in eps:
        c.post("/api/files/check", headers=H, json={"app": "sonarr", "ids": [100 + n]})
    drain()
    f2 = fstat(2)
    check(f2["status"] == "fixed", f"E02 re-timed -> {f2['status']}: {f2['detail']}")
    from app import subs
    fixed = subs.load(stem[2] + ".en.srt")
    tmap = {x: s for s, e, x in truth if "♪" not in x}
    errs = sorted(abs(cue.start - tmap[cue.text]) for cue in fixed.cues if cue.text in tmap)
    check(errs and errs[int(len(errs) * 0.98)] <= 0.35, f"E02 lines now within 0.35s (median {errs[len(errs)//2]:.3f}s)")
    bdir = os.path.join(SHOW, ".subarr-backup")
    check(os.path.isdir(bdir) and any(x.endswith("S01E02.en.srt") for x in os.listdir(bdir)), "E02 original kept in .subarr-backup")
    check(fstat(3)["status"] == "generated" and os.path.isfile(stem[3] + ".en.srt"),
          f"E03 subtitle generated -> {fstat(3)['detail']}")
    check(fstat(4)["status"] == "generated" and os.path.isfile(stem[4] + ".en.srt") and not os.path.isfile(stem[4] + ".srt"),
          "E04 replaced: new .en.srt written, wrong untagged .srt moved to backup")
    from app import media
    check(fstat(5)["status"] == "fixed" and os.path.isfile(stem[5] + ".en.srt"),
          f"E05 embedded track re-timed into a .en.srt -> {fstat(5)['detail']}")
    check(media.probe(eps[5])["subs"] == [] and len(media.probe(eps[5])["audio"]) == 1,
          "E05 bad embedded track remuxed out (audio kept)")
    g = subs.load(stem[3] + ".en.srt")
    check(len(g.cues) > 50 and all(len(l) <= 42 for cu in g.cues for l in cu.text.split("\n")),
          f"generated subtitle has {len(g.cues)} readable lines")

    # ---- nothing re-checks in a loop after Subarr's own writes
    engine.sync_files("sonarr", 1)
    check(engine.queue_size() == 0, "Subarr's own writes don't trigger re-checks")

    # ---- restore
    ch = db.q1("SELECT * FROM changes WHERE file_id=102 AND status='active'")
    c.post(f"/api/changes/{ch['id']}/restore", headers=H, json={})
    drain()
    check(open(stem[2] + ".en.srt").read() == ORIG2 and fstat(2)["status"] == "ignored",
          "Restore puts the original back and leaves the file alone")

    # ---- pages
    for p in ("/series", "/movies", "/item/sonarr/1", "/queue", "/queue?tab=fixed", "/activity", "/settings"):
        r = c.get(p)
        check(r.status_code == 200 and "Subarr" in r.text, f"page {p} renders")
    r = c.get("/item/sonarr/1")
    check("Spots checked" in r.text and "Restore original" in r.text, "item page shows checked spots and restore")
    r = c.post("/api/webhook/sonarr", json={"eventType": "Test"})
    check(r.status_code == 401, "webhook needs the API key")
    key = settings.get("api_key")
    r = c.post(f"/api/webhook/sonarr?apikey={key}", json={"eventType": "Download", "series": {"id": 1}})
    check(r.status_code == 200 and engine.queue_size() >= 1, "webhook queues a sync")
    drain()
    c.post("/api/items/disable", headers=H, json={"app": "sonarr", "ids": [1]})
    for p in eps.values():
        os.utime(p, None)  # files "change": an unmonitored show must not be re-checked
    engine.sync_files("sonarr", 1)
    check(engine.queue_size() == 0, "unmonitored show isn't re-checked when files change")

shutil.rmtree(MEDIA, ignore_errors=True)
shutil.rmtree(CFG, ignore_errors=True)
print("ALL PASSED" if ok else "SOME TESTS FAILED")
sys.exit(0 if ok else 1)
