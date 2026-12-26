"""Whole-app test: fake Sonarr, a synthetic show on disk, the real engine and web UI.

Run:  python -m tests.test_app
Whisper is simulated from the known script (no model download); ffmpeg, voice detection and file handling are real.
"""
import json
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
# E08: right words, timing all over the place (wanders up and down every few lines: no shift/stretch fits)
eps[8] = os.path.join(SHOW, "Test Show - S01E08.mkv")
shutil.copy(os.path.join(build, "episode.mkv"), eps[8])
stem[8] = os.path.splitext(eps[8])[0]
import random as _r  # noqa: E402
_rnd, _off, wander = _r.Random(8), 0.0, []
for k, (s_, e_, t_) in enumerate(truth):
    if k % 6 == 0:
        _off = _rnd.choice([-1, 1]) * _rnd.uniform(1.5, 4)
    wander.append((s_ + _off, e_ + _off, t_))
with open(stem[8] + ".en.srt", "w") as f:
    f.write(fixtures.srt(wander).replace("captain", "captian"))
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
# ------------------------------------------------------------------ fake Bazarr (same API as Bazarr 1.6)
from fastapi import Form, Request, Response  # noqa: E402
B = {"history": [], "blacklist": set(), "downloads": 0}
BAZARR_CANDS = {   # episode 14 (E04): a wrong one that scores higher, and the right one
    14: [{"provider": "opensubtitlescom", "subtitle": "bad-1", "score": 95, "language": "en", "forced": "False",
          "hearing_impaired": "False", "url": "https://x/bad", "release_info": ["Bad.Release"], "matches": []},
         {"provider": "subdl", "subtitle": "good-1", "score": 80, "language": "en", "forced": "False",
          "hearing_impaired": "False", "url": "https://x/good", "release_info": ["Good.Release"], "matches": []}]}


def bz_text(sid):
    rows = [(s, e + .3, t) for s, e, t in (other if sid.startswith("bad") else script)]
    return fixtures.srt(rows)


def bz_write(ep, cand):
    n = ep - 10
    local_path = stem[n] + ".en.srt"
    with open(local_path, "w") as fh:
        fh.write(bz_text(cand["subtitle"]))
    B["downloads"] += 1
    B["history"].append({"sonarrEpisodeId": ep, "provider": cand["provider"], "subs_id": cand["subtitle"],
                         "subtitles_path": "/tv/Test Show/Season 01/" + os.path.basename(local_path),
                         "language": {"code2": "en", "name": "English"}, "blacklisted": False})


@mock.get("/bazarr/api/system/status")
def b_status():
    return {"data": {"bazarr_version": "1.6.2"}}


BAZARR_SERIES = {}   # Bazarr's series list: {sonarr series id: profileId}; missing -> unknown to Bazarr


@mock.get("/bazarr/api/series")
def bz_series(request: Request):
    sid = int(request.query_params.get("seriesid[]"))
    return {"data": [{"sonarrSeriesId": sid, "profileId": BAZARR_SERIES[sid]}] if sid in BAZARR_SERIES else []}


BAZARR_PROFILES = [{"profileId": 1, "name": "English + Spanish", "items": [{"language": "en"}, {"language": "es"}]},
                   {"profileId": 2, "name": "English", "items": [{"language": "en"}]}]


@mock.get("/bazarr/api/system/languages/profiles")
def bz_profiles():
    return BAZARR_PROFILES


BAZARR_SCANS = []


@mock.patch("/bazarr/api/series")
def bz_series_action(seriesid: int = Form(...), action: str = Form(...)):
    if action == "scan-disk":
        BAZARR_SCANS.append(seriesid)
    if action == "sync":
        BAZARR_SERIES.setdefault(seriesid, None)
    return Response(status_code=204)


@mock.post("/bazarr/api/series")
def bz_series_profile(seriesid: int = Form(...), profileid: str = Form(...)):
    BAZARR_SERIES[seriesid] = int(profileid)
    return Response(status_code=204)


@mock.get("/bazarr/api/providers/episodes")
def b_search(episodeid: int):
    return {"data": BAZARR_CANDS.get(episodeid, [])}


@mock.post("/bazarr/api/providers/episodes")
def b_download(seriesid: int = Form(), episodeid: int = Form(), provider: str = Form(), subtitle: str = Form(),
               hi: str = Form(), forced: str = Form(), original_format: str = Form()):
    cand = next(c for c in BAZARR_CANDS[episodeid] if c["subtitle"] == subtitle)
    bz_write(episodeid, cand)
    return None


@mock.get("/bazarr/api/episodes/history")
def b_history(episodeid: int, length: int = -1):
    return {"data": [dict(h, blacklisted=h["subs_id"] in B["blacklist"]) for h in B["history"]
                     if h["sonarrEpisodeId"] == episodeid]}


@mock.post("/bazarr/api/episodes/blacklist")
def b_blacklist(seriesid: int = Form(), episodeid: int = Form(), provider: str = Form(), subs_id: str = Form(),
                language: str = Form(), subtitles_path: str = Form()):
    B["blacklist"].add(subs_id)
    local_path = subtitles_path.replace("/tv/", MEDIA + "/tv/", 1)
    if os.path.isfile(local_path):
        os.remove(local_path)
    # like Bazarr: search again right away and take the best one that isn't blacklisted
    nxt = next((c for c in BAZARR_CANDS.get(episodeid, []) if c["subtitle"] not in B["blacklist"]), None)
    if nxt:
        bz_write(episodeid, nxt)
    return None


# ------------------------------------------------------------------ fake Dubbarr (the sister app's peer API)
D = {"audio": {}, "nodub": [], "busy": set(), "locks": [], "features": [], "strip": []}


@mock.get("/dubbarr/api/peer/hello")
def d_hello():
    return {"app": "dubbarr", "version": "9.9-test", "features": D["features"]}


@mock.post("/dubbarr/api/peer/strip")
def d_strip(body: dict):
    D["strip"].append(body)
    from fastapi.responses import JSONResponse as _J
    return _J({"queued": True}, 202)


@mock.get("/dubbarr/api/peer/files")
def d_files(app: str, item_id: int):
    return {"files": {str(100 + n): {"status": "ok", "label": "English ✓", "class": "ok",
                                     "audio": D["audio"].get(100 + n, ["eng"]), "nodub": (100 + n) in D["nodub"]}
                      for n in eps}}


@mock.get("/dubbarr/api/peer/nodub")
def d_nodub(app: str):
    return {"files": [{"item_id": 1, "file_id": f} for f in D["nodub"]]}


@mock.post("/dubbarr/api/peer/lock")
def d_lock(body: dict):
    D["locks"].append(body["key"])
    from fastapi.responses import JSONResponse as _J
    return _J({"ok": False}, 409) if body["key"] in D["busy"] else {"ok": True}


@mock.post("/dubbarr/api/peer/unlock")
def d_unlock(body: dict):
    return {"ok": True}


PORT = 18990
threading.Thread(target=lambda: uvicorn.run(mock, host="127.0.0.1", port=PORT, log_level="error"), daemon=True).start()
time.sleep(1.5)

from app import asr, db, settings  # noqa: E402
from app import subs as subs_mod  # noqa: E402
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


def fake_transcribe(samples, model, language=None, task="transcribe", full=False, hotwords=None):
    if full:
        state["t0"] = 0.0
        state["hotwords"] = hotwords
        state["model"] = model
    return fw(samples, language)


asr.backend.transcribe = fake_transcribe


def drain():
    """Run queued jobs until the queues are empty (the worker thread isn't started in tests)."""
    n = 0
    while engine.queue_size() and n < 200:
        job = engine.take({lane: True for lane in engine.LANES})
        getattr(engine, "job_" + job[0])(*job[1:])
        n += 1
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
    c.post("/api/settings", headers=H, json={"subs_only_mine": False})  # clean-up has its own block at the end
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
    check(c.post("/api/settings/test/bazarr", headers=H, json={"url": f"http://127.0.0.1:{PORT}/bazarr",
                                                                "api_key": "bk"}).json().get("version") == "1.6.2",
          "Bazarr connection test")
    c.post("/api/settings", headers=H, json={"dry_run": False, "auto_generate_missing": True,
                                              "remove_bad_embedded": True, "bazarr_url": f"http://127.0.0.1:{PORT}/bazarr",
                                              "bazarr_api_key": "bk"})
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
    f4 = fstat(4)
    check(f4["status"] == "replaced", f"E04 wrong subtitle replaced via Bazarr -> {f4['status']}: {f4['detail']}")
    got = subs.load(stem[4] + ".en.srt") if os.path.isfile(stem[4] + ".en.srt") else None
    check(got and got.cues[5].text == truth[5][2] and not os.path.isfile(stem[4] + ".srt"),
          "E04 now has Bazarr's right subtitle; the wrong untagged .srt is gone (kept in backup)")
    check("bad-1" in B["blacklist"] and B["downloads"] == 2,
          "E04 Bazarr's higher-scoring wrong pick was blacklisted, its next pick checked and kept")
    check(fstat(3)["status"] == "generated", "E03: nothing on Bazarr, so Whisper generated one")
    f8 = fstat(8)
    check(f8["status"] == "fixed" and "line by line" in (f8["detail"] or ""),
          f"E08 messy timing: old lines kept and re-timed line by line -> {f8['status']}: {f8['detail']}")
    g8 = subs.load(stem[8] + ".en.srt")
    e8 = sorted(abs(cue.start - tmap[cue.text]) for cue in g8.cues if cue.text in tmap)
    check(e8 and e8[int(len(e8) * 0.95)] <= 0.35 and any("captian" in cue.text for cue in g8.cues),
          f"E08 95% of lines within 0.35s (median {e8[len(e8)//2]:.3f}s, 95th {e8[int(len(e8)*0.95)]:.2f}s) and its own wording kept")
    from app import media
    check(fstat(5)["status"] == "fixed" and os.path.isfile(stem[5] + ".en.srt"),
          f"E05 embedded track re-timed into a .en.srt -> {fstat(5)['detail']}")
    check(media.probe(eps[5])["subs"] == [] and len(media.probe(eps[5])["audio"]) == 1,
          "E05 bad embedded track remuxed out (audio kept)")
    check(fstat(7)["status"] == "generated" and media.probe(eps[7])["subs"] == [],
          f"E07 bad PGS: new subtitle generated and the bad picture track stripped -> {fstat(7)['detail']}")
    check(len(media.probe(eps[6])["subs"]) == 1, "E06 good PGS track left alone")
    g = subs.load(stem[3] + ".en.srt")
    check(len(g.cues) > 50 and all(len(l) <= 42 for cu in g.cues for l in cu.text.split("\n")),
          f"generated subtitle has {len(g.cues)} readable lines")

    # ---- hints: the show's word list and the show title reach Whisper
    c.post("/api/items/sonarr/1/words", headers=H, json={"words": "Nakamura, Odessa"})
    c.post("/api/files/generate", headers=H, json={"app": "sonarr", "ids": [103]})
    drain()
    hw = state.get("hotwords") or ""
    check(hw.startswith("Nakamura, Odessa") and "Test Show" in hw, f"Whisper got the name hints: {hw!r}")

    # ---- Regenerate with a bigger model: uses the ORIGINAL subtitle, not Subarr's own earlier output
    r = c.get("/item/sonarr/1")
    check("Regenerate" in r.text and "suggested" in r.text, "Regenerate menu shown on generated episodes")
    before8 = open(stem[8] + ".en.srt").read()
    c.post("/api/files/regenerate", headers=H, json={"app": "sonarr", "ids": [108], "model": "large-v3"})
    drain()
    f8b = fstat(8)
    src8 = db.jload(f8b["source"], {})
    check(state.get("model") == "large-v3" and src8.get("model") == "large-v3", "E08 regenerated with large-v3")
    g8b = subs.load(stem[8] + ".en.srt")
    check(any("captian" in cue.text for cue in g8b.cues) and "line by line" in f8b["detail"],
          "E08 regenerate re-used the original subtitle's lines (not Subarr's own output)")
    ch8 = db.q("SELECT * FROM changes WHERE file_id=108 AND status='active' ORDER BY id")
    c.post(f"/api/changes/{ch8[-1]['id']}/restore", headers=H, json={})
    drain()
    check(open(stem[8] + ".en.srt").read() == before8, "Restore after regenerating goes back to the previous version")
    c.post("/api/files/generate", headers=H, json={"app": "sonarr", "ids": [103], "model": "large-v3-turbo"})
    drain()
    check(state.get("model") == "large-v3-turbo", "Generate with a chosen model uses it")
    c.post("/api/files/generate", headers=H, json={"app": "sonarr", "ids": [103]})
    drain()
    check(state.get("model") == "small", "Generate without a choice uses the Settings default (auto = small on CPU)")
    page = c.get("/item/sonarr/1").text
    check("Generate all" in page or "Generate ▾" in page or "Default" in page, "Generate menus show the model choices")
    c.post("/api/files/regenerate", headers=H, json={"app": "sonarr", "ids": [103], "model": "nope"})
    check(fstat(3)["status"] == "generated", "an unknown model is refused")

    # ---- nothing re-checks in a loop after Subarr's own writes
    engine.sync_files("sonarr", 1)
    check(engine.queue_size() == 0, "Subarr's own writes don't trigger re-checks")

    # ---- restore
    ch = db.q1("SELECT * FROM changes WHERE file_id=102 AND status='active'")
    c.post(f"/api/changes/{ch['id']}/restore", headers=H, json={})
    drain()
    check(open(stem[2] + ".en.srt").read() == ORIG2 and fstat(2)["status"] == "ignored",
          "Restore puts the original back and leaves the file alone")

    # ---- Restore undoes a Bazarr replacement: the original (wrong) untagged file comes back
    ch4 = db.q1("SELECT * FROM changes WHERE file_id=104 AND kind='bazarr' AND status='active'")
    c.post(f"/api/changes/{ch4['id']}/restore", headers=H, json={})
    drain()
    check(os.path.isfile(stem[4] + ".srt") and not os.path.isfile(stem[4] + ".en.srt"),
          "Restore puts the original subtitle back and removes Bazarr's")

    # ---- daily limit: no more downloads today -> waits
    c.post("/api/settings", headers=H, json={"bazarr_daily_limit": 1})
    c.post("/api/files/bazarr", headers=H, json={"app": "sonarr", "ids": [104]})
    drain()
    check(fstat(4)["status"] == "bazarr_wait", f"daily limit reached -> waits for tomorrow: {fstat(4)['detail']}")
    check(os.path.isfile(stem[4] + ".srt"), "while waiting, the file is left as it was")
    c.post("/api/settings", headers=H, json={"bazarr_daily_limit": 20})

    # ---- pages
    for p in ("/series", "/movies", "/item/sonarr/1", "/queue", "/queue?tab=fixed", "/activity", "/settings"):
        r = c.get(p)
        check(r.status_code == 200 and "Subarr" in r.text, f"page {p} renders")
    r = c.get("/item/sonarr/1")
    check("Check all" in r.text and "sacts" in r.text, "show and season headers have Check all")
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

    # ---- Check All on an unmonitored show: checks and reports, changes nothing (dry run is off here)
    with open(stem[1] + ".en.srt", "w") as fh:
        fh.write(ORIG2)  # E01 now has a 2.2 s late subtitle
    r = c.post("/api/library/check", headers=H, json={"app": "sonarr"})
    check(r.json().get("queued") == 1, "Check All queues every show")
    drain()
    f1 = fstat(1)
    check(f1["status"] == "out_of_sync" and "Not monitored" in (f1["detail"] or ""),
          f"unmonitored E01 reported out of sync -> {f1['detail']}")
    check(open(stem[1] + ".en.srt").read() == ORIG2, "...and nothing was changed on disk")
    check(fstat(2)["status"] == "ignored", "episodes you set to Ignore are left out of Check All")
    page = c.get("/series").text
    check('class="report"' in page and "Out of sync" in page and "Check<br>All" in page,
          "library shows the report tiles and a Check All button")

with TestClient(app, base_url="http://localhost") as c:
    c.get("/login")
    csrf = c.cookies.get("subarr_csrf")
    c.post("/login", data={"csrf": csrf, "username": "me", "password": "password123"})
    H = {"X-CSRF-Token": csrf}
    from app import peer
    # ---- connecting
    r = c.post("/api/settings/test/dubbarr", headers=H, json={"url": f"http://127.0.0.1:{PORT}/dubbarr", "api_key": "dk"})
    check(r.json().get("version") == "9.9-test", "Dubbarr connection test")
    r = c.post("/api/settings/test/dubbarr", headers=H, json={"url": f"http://127.0.0.1:{PORT}/bazarr", "api_key": "dk"})
    check(r.status_code == 400, f"a wrong address is reported: {r.json().get('error')}")
    c.post("/api/settings", headers=H, json={"dubbarr_url": f"http://127.0.0.1:{PORT}/dubbarr", "dubbarr_api_key": "dk"})
    key = settings.get("api_key")
    check(c.get("/api/peer/hello", headers={"X-Api-Key": key}).json().get("app") == "subarr",
          "Subarr answers Dubbarr's hello (with its API key)")
    check(TestClient(app).get("/api/peer/hello").status_code in (401, 303), "...and not without it")

    # ---- each shows the other's status
    page = c.get("/item/sonarr/1").text
    check("Dub: English ✓" in page and "Open in Dubbarr" in page, "episode page shows Dubbarr's dub status and a link")
    pf = c.get("/api/peer/files?app=sonarr&item_id=1", headers={"X-Api-Key": key}).json()
    check(pf["files"]["101"]["label"] and pf["url"] == "/item/sonarr/1", "Dubbarr can read Subarr's subtitle status")

    # ---- Dubbarr's ears beat the tags: it says E06's audio is Japanese, so the check runs in timing mode
    D["audio"][106] = ["jpn"]
    c.post("/api/files/check", headers=H, json={"app": "sonarr", "ids": [101]})
    D["audio"][101] = ["jpn"]
    c.post("/api/files/check", headers=H, json={"app": "sonarr", "ids": [101]})
    drain()
    v1 = db.jload(fstat(1)["verdict"], {})
    check(v1.get("mode") == "timing", f"audio Dubbarr heard as Japanese is checked in timing mode -> {v1.get('mode')}")
    D["audio"].pop(101)

    # ---- no dub: Subarr looks after it even though the show isn't monitored (acts, not report-only)
    D["nodub"] = [101]
    engine.job_full_scan()
    drain()
    f1 = fstat(1)
    check(f1["status"] == "fixed", f"no-dub E01 fixed although unmonitored -> {f1['status']}: {f1['detail']}")

    # ---- taking turns on a video
    k = peer.key("sonarr", 105)
    r = c.post("/api/peer/lock", headers={"X-Api-Key": key}, json={"key": k, "owner": "dubbarr"})
    check(r.status_code == 200, "Dubbarr can take a file")
    check(not peer.take(k, "subarr"), "...then Subarr can't rewrite it")
    check(c.post("/api/peer/lock", headers={"X-Api-Key": key}, json={"key": k, "owner": "other"}).status_code == 409,
          "...and nobody else gets it")
    c.post("/api/peer/unlock", headers={"X-Api-Key": key}, json={"key": k, "owner": "dubbarr"})
    check(peer.take(k, "subarr"), "after unlock Subarr can")
    peer.release(k, "subarr")
    D["busy"].add(peer.key("sonarr", 106))
    try:
        with peer.file_lock("sonarr", 106, wait=0):
            got = True
    except peer.Busy:
        got = False
    check(not got and peer.key("sonarr", 106) in D["locks"], "Subarr asks Dubbarr first, and waits while it's busy")
    with peer.file_lock("sonarr", 105, wait=0):
        held = not peer.take(peer.key("sonarr", 105), "dubbarr")
    check(held, "while Subarr rewrites a video, Dubbarr is told no")

with TestClient(app, base_url="http://localhost") as c:
    c.get("/login")
    csrf = c.cookies.get("subarr_csrf")
    c.post("/login", data={"csrf": csrf, "username": "me", "password": "password123"})
    H = {"X-CSRF-Token": csrf}
    # ---- files checked by older versions (no track number saved) must not break the episode page
    db.x("UPDATE files SET source=? WHERE app='sonarr' AND file_id=106", ('{"kind": "image", "codec": "hdmv_pgs_subtitle", "lang": "eng"}',))
    db.x("UPDATE files SET source=? WHERE app='sonarr' AND file_id=105", ('{"kind": "embedded", "lang": "eng"}',))
    r = c.get("/item/sonarr/1")
    check(r.status_code == 200 and "Embedded picture track" in r.text, "episode page works with old saved results")

    # ---- library selection: Fix all re-times the out-of-sync files of the selected shows
    D["nodub"] = []          # (earlier: "no dub" makes Subarr act on its own; here we press the buttons)
    engine.nodub["sonarr"] = set()
    with open(stem[1] + ".en.srt", "w") as fh:
        fh.write(ORIG2)                                   # 2.2 s late again
    c.post("/api/library/check", headers=H, json={"app": "sonarr"})
    drain()
    check(fstat(1)["status"] == "out_of_sync", "E01 out of sync before Fix all")
    page = c.get("/series").text
    check("/api/items/fix" in page and "/api/items/generate" in page, "selection bar has Fix all and Generate all")
    r = c.post("/api/items/fix", headers=H, json={"app": "sonarr", "ids": [1]})
    check(r.json().get("queued", 0) >= 1, f"Fix all queued {r.json().get('queued')} file(s)")
    drain()
    check(fstat(1)["status"] == "fixed", f"Fix all re-timed E01 -> {fstat(1)['status']}")

    # ---- a Fix that can't work stops at red (Can't be fixed): no automatic generating
    with open(stem[1] + ".en.srt", "w") as fh:
        fh.write(fixtures.srt([(s_, e_ + .3, t_) for s_, e_, t_ in other]))   # another episode's subtitle
    c.post("/api/files/fix", headers=H, json={"app": "sonarr", "ids": [101]})
    drain()
    f1 = fstat(1)
    check(f1["status"] == "bad" and "Use Generate" in (f1["detail"] or ""),
          f"failed Fix -> Can't be fixed, waiting for you: {f1['status']}: {(f1['detail'] or '')[-60:]}")

    # ---- Try Bazarr for the selection: nothing on Bazarr -> stays red, nothing generated
    r = c.post("/api/items/bazarr", headers=H, json={"app": "sonarr", "ids": [1]})
    check(r.json().get("queued", 0) >= 1, "Try Bazarr queued the red file(s)")
    drain()
    f1 = fstat(1)
    check(f1["status"] == "bad" and "Bazarr had nothing better" in (f1["detail"] or ""),
          f"nothing on Bazarr: stays Can't be fixed, nothing generated -> {f1['status']}")

    # ---- then Generate all, with a chosen model
    state.pop("model", None)
    r = c.post("/api/items/generate", headers=H, json={"app": "sonarr", "ids": [1], "model": "large-v3"})
    check(r.json().get("queued", 0) >= 1, "Generate all queued the red file(s)")
    drain()
    check(fstat(1)["status"] in ("generated", "fixed", "replaced") and state.get("model") == "large-v3",
          f"generated with the chosen model -> {fstat(1)['status']}, model {state.get('model')}")

    # ---- Try Bazarr with a good subtitle on Bazarr: downloaded, checked by listening, kept
    with open(stem[1] + ".en.srt", "w") as fh:
        fh.write(fixtures.srt([(s_, e_ + .3, t_) for s_, e_, t_ in other]))
    c.post("/api/files/check", headers=H, json={"app": "sonarr", "ids": [101]})
    drain()
    BAZARR_CANDS[11] = [dict(BAZARR_CANDS[14][1], subtitle="good-11")]
    c.post("/api/items/bazarr", headers=H, json={"app": "sonarr", "ids": [1]})
    drain()
    f1 = fstat(1)
    check(f1["status"] == "replaced" and "in sync" in (f1["detail"] or "").lower(),
          f"Try Bazarr: Bazarr's subtitle checked in sync and kept -> {f1['status']}")

    # ---- anime: subtitles translated from another script, timed right, plus signs nobody says
    from app.engine import engine as E
    check(E.anime_reason({"meta": json.dumps({"series_type": "anime"})}) == "Sonarr's series type is Anime",
          "Sonarr series type Anime is detected")
    check(bool(E.anime_reason({"meta": json.dumps({"tags": ["Anime"]})})), "an 'anime' tag is detected")
    check(not E.anime_reason({"anime": 0, "meta": json.dumps({"series_type": "anime"})}), "Never overrides detection")
    words = [t for _, _, t in other]
    trans = [(s_, e_ + .3, words[i % len(words)]) for i, (s_, e_, _) in enumerate(script)]
    trans += [(410.0, 413.0, "SHIBUYA STATION"), (430.0, 433.0, "{\\an8}Closed for repairs"),
              (440.0, 444.0, "TL Note: senpai means upperclassman")]
    with open(stem[1] + ".en.srt", "w") as fh:
        fh.write(fixtures.srt(sorted(trans)))
    c.post("/api/files/check", headers=H, json={"app": "sonarr", "ids": [101]})
    drain()
    f1 = fstat(1)
    check(f1["status"] == "bad", f"not anime: a translation's words don't match the dub -> {f1['status']}")
    r = c.post("/api/items/sonarr/1/anime", headers=H, json={"mode": "on"})
    check(r.status_code == 200, "anime can be switched on for a show")
    c.post("/api/files/check", headers=H, json={"app": "sonarr", "ids": [101]})
    drain()
    f1 = fstat(1)
    check(f1["status"] == "in_sync" and "Anime" in (f1["detail"] or ""),
          f"anime: timing checked against the dub with slack -> {f1['status']}: {(f1['detail'] or '')[-120:]}")
    page = c.get("/item/sonarr/1").text
    check('>Anime</span>' in page and "Always anime" in page, "show page has the Anime chip and switch")
    # an anime translation 2.5 s late: re-timed and confirmed the same way (timing, signs left out)
    with open(stem[1] + ".en.srt", "w") as fh:
        fh.write(fixtures.srt([(s_ + 2.5, e_ + 2.5, t_) for s_, e_, t_ in sorted(trans)]))
    c.post("/api/files/check", headers=H, json={"app": "sonarr", "ids": [101]})
    drain()
    check(fstat(1)["status"] == "out_of_sync", f"anime: 2.5s late found -> {fstat(1)['status']}")
    c.post("/api/files/fix", headers=H, json={"app": "sonarr", "ids": [101]})
    drain()
    f1 = fstat(1)
    check(f1["status"] == "fixed", f"anime: re-timed and confirmed by timing -> {f1['status']}: {(f1['detail'] or '')[:160]}")
    c.post("/api/items/sonarr/1/anime", headers=H, json={"mode": "auto"})

    # ---- files without stored episode IDs: looked up from Sonarr when Bazarr is asked
    db.x("UPDATE files SET ep_ids=NULL WHERE app='sonarr' AND file_id=103")
    ids = engine.lookup_ep_ids("sonarr", db.q1("SELECT * FROM files WHERE app='sonarr' AND file_id=103"))
    check(bool(ids) and db.q1("SELECT ep_ids FROM files WHERE app='sonarr' AND file_id=103")["ep_ids"],
          f"missing episode IDs are looked up and kept -> {ids}")

    # ---- Try Bazarr sets the show up in Bazarr first (synced + an English-only profile)
    act = db.q1("SELECT message AS detail FROM activity WHERE title LIKE 'Bazarr: set up%' ORDER BY id LIMIT 1")
    check(BAZARR_SERIES.get(1) == 2 and act and "added it to bazarr" in act["detail"].lower() and "“English”" in act["detail"],
          f"Try Bazarr added the show to Bazarr and gave it the English profile -> {BAZARR_SERIES} {act}")
    from app import bazarr as BZ
    bz = BZ.Bazarr()
    BAZARR_SERIES[7] = None
    check("English + Spanish" in bz.ensure_profile("sonarr", 7, "en", "eng", "English + Spanish"),
          "a profile named in Settings is used")
    check(bz.ensure_profile("sonarr", 7, "en", "eng") == "", "nothing to do when it already has one")
    BAZARR_SERIES[8] = None
    try:
        bz.ensure_profile("sonarr", 8, "fr", "fre")
        msg = ""
    except BZ.BazarrError as e:
        msg = str(e)
    check("no languages profile with your language" in msg, "no profile with your language: says so")

    # ---- files written with an extra name (Show.en.Subarr.srt): renamed once so Bazarr sees them
    settings.set("output_tag", "Subarr")
    tagged, plain = stem[6] + ".en.Subarr.srt", stem[6] + ".en.srt"
    with open(tagged, "w") as fh:
        fh.write(fixtures.srt(truth))
    with open(plain, "w") as fh:
        fh.write(fixtures.srt(other))
    f6 = fstat(6)
    db.x("UPDATE files SET source=? WHERE app='sonarr' AND file_id=106",
         (json.dumps({"kind": "sidecar", "path": tagged, "written": tagged, "lang": "eng"}),))
    BAZARR_SCANS.clear()
    n = engine.rename_tagged_files()
    with open(plain) as fh:
        now_text = fh.read()
    src6 = json.loads(fstat(6)["source"])
    check(n == 1 and not os.path.exists(tagged) and now_text == fixtures.srt(truth) and src6["written"] == plain,
          f"Show.en.Subarr.srt renamed to Show.en.srt, Subarr's version kept -> {n}, {src6.get('written')}")
    check(any(".en.srt" in fn for fn in os.listdir(os.path.join(SHOW, ".subarr-backup"))) and BAZARR_SCANS == [1],
          f"the other .en.srt went to the backup; Bazarr asked to re-read the show -> {BAZARR_SCANS}")
    check(settings.get("output_tag") == "" and engine.rename_tagged_files() == 0, "only once")
    from app import writer as WR
    check(WR.target_path("/m/Show - S01E01.mkv", "eng", "srt") == "/m/Show - S01E01.en.srt", "new files: Show.en.srt")
    db.x("UPDATE files SET source=? WHERE app='sonarr' AND file_id=106", (f6["source"],))
    os.remove(plain)

    # ---- once: SRT files Subarr wrote earlier with \h codes are cleaned
    pth = stem[6] + ".en.srt"
    with open(pth, "w") as fh:
        fh.write("1\n00:00:01,000 --> 00:00:02,000\nHello\\hthere\n")
    keep6 = fstat(6)["source"]
    db.x("UPDATE files SET source=? WHERE app='sonarr' AND file_id=106", (json.dumps({"kind": "sidecar", "path": pth}),))
    settings.set("_srt_cleaned_v", 0)
    n = engine.clean_written_srt()
    with open(pth) as fh:
        txt = fh.read()
    check(n >= 1 and "Hello there" in txt and engine.clean_written_srt() == 0, f"written SRT cleaned once -> {txt!r}")
    ch = db.q1("SELECT kind FROM changes WHERE path=? ORDER BY id DESC LIMIT 1", (pth,))
    check(ch and ch["kind"] == "clean", "a checked (not written) subtitle is cleaned too, with Restore")
    os.remove(pth)
    db.x("UPDATE files SET source=? WHERE app='sonarr' AND file_id=106", (keep6,))

    # ---- Bazarr's search crashing (HTTP 500): explained in words
    BAZARR_SERIES[1] = None
    m = bz.explain_search_error("sonarr", 1, BZ.BazarrError("HTTP 500", 500))
    check("no languages profile" in m, f"500 + no profile -> {m[:70]}")
    BAZARR_SERIES.clear()
    check("doesn't have this show" in bz.explain_search_error("sonarr", 1, BZ.BazarrError("HTTP 500", 500)),
          "500 + show unknown to Bazarr")
    check("path mappings" in bz.explain_search_error("sonarr", 1, BZ.BazarrError(
        "Bazarr providers/episodes returned HTTP 500: Episode file not found. Path mapping issue?", 500)),
          "500 + Bazarr can't find the file")
    BAZARR_SERIES[1] = 2
    check("System → Logs" in bz.explain_search_error("sonarr", 1, BZ.BazarrError("HTTP 500", 500)),
          "500 otherwise -> points to Bazarr's logs")

    # ---- subtitle clean-up: only English (one regular, one SDH), other languages out
    def mux(tracks):
        """E05 with these embedded subtitle tracks: [(cues, lang, title)]."""
        args, maps, meta = [], ["-map", "0:v?", "-map", "0:a"], []
        for i, (cues, lang, title) in enumerate(tracks):
            pth = os.path.join(build, f"t{i}.srt")
            with open(pth, "w") as fh:
                fh.write(fixtures.srt(cues))
            args += ["-i", pth]
            maps += ["-map", str(i + 1)]
            meta += [f"-metadata:s:s:{i}", f"language={lang}", f"-metadata:s:s:{i}", f"title={title}"]
        subprocess.run(["ffmpeg", "-v", "error", "-i", os.path.join(build, "episode.mkv"), *args, *maps, "-c", "copy",
                        *meta, "-y", eps[5]], check=True)
        for fn in os.listdir(SHOW):
            if fn.startswith("Test Show - S01E05") and not fn.endswith(".mkv"):
                os.remove(os.path.join(SHOW, fn))

    spa = [(s_, e_, "hola") for s_, e_, _ in truth if s_ > 2]
    mux([(truth, "eng", ""), (spa, "spa", ""), (truth, "eng", "English (2)"), (truth, "eng", "English SDH")])
    with open(stem[5] + ".fr.srt", "w") as fh:
        fh.write(fixtures.srt(spa))
    c.post("/api/items/enable", headers=H, json={"app": "sonarr", "ids": [1]})
    c.post("/api/settings", headers=H, json={"subs_only_mine": True, "dry_run": False})
    c.post("/api/files/check", headers=H, json={"app": "sonarr", "ids": [105]})
    drain()
    from app import media as M
    left = [(t["lang"], t["sdh"]) for t in M.probe(eps[5])["subs"]]
    f5 = fstat(5)
    check(left == [("eng", False), ("eng", True)],
          f"clean-up: Spanish and the extra English track removed, English + SDH kept -> {left} ({f5['status']})")
    check(not os.path.exists(stem[5] + ".fr.srt") and any(
        "fr.srt" in fn for fn in os.listdir(os.path.join(SHOW, ".subarr-backup"))), "French file moved to backup")
    row = db.q1("SELECT sig, tidy_sig FROM files WHERE app='sonarr' AND file_id=105")
    check(f5["status"] == "in_sync" and row["sig"] == row["tidy_sig"],
          f"after clean-up the verdict stands, no re-check -> {f5['status']}")
    drain()
    check(db.q1("SELECT COUNT(*) n FROM activity WHERE title LIKE 'Tidied subtitles%'")["n"] == 1,
          f"cleaned up once, not again -> {[dict(r) for r in db.q("SELECT title, message FROM activity WHERE title LIKE 'Tidied subtitles%'")]}")
    key = settings.get("api_key")
    pol = c.get("/api/peer/subs_policy", headers={"X-Api-Key": key}).json()
    check(pol == {"keep_all": False, "languages": ["eng"]}, f"policy for Dubbarr -> {pol}")
    c.post("/api/settings", headers=H, json={"subs_also_keep": "Japanese"})
    check(c.get("/api/peer/subs_policy", headers={"X-Api-Key": key}).json()["languages"] == ["eng", "jpn"],
          "also-keep languages are shared")
    c.post("/api/settings", headers=H, json={"subs_also_keep": ""})

    # with Dubbarr able to take it: handed over, file left as is
    from app import peer
    D["features"] = ["strip_request"]
    peer._info["t"] = 0
    mux([(truth, "eng", ""), (spa, "spa", "")])
    c.post("/api/files/check", headers=H, json={"app": "sonarr", "ids": [105]})
    drain()
    left = [t["lang"] for t in M.probe(eps[5])["subs"]]
    req = D["strip"][-1] if D["strip"] else {}
    check(left == ["eng", "spa"] and [t["lang"] for t in req.get("tracks", [])] == ["spa"] and req.get("file_id") == 105,
          f"handed to Dubbarr: {req.get('tracks')} (file now {left})")
    row = db.q1("SELECT tidy_sig FROM files WHERE app='sonarr' AND file_id=105")
    check((row["tidy_sig"] or "").startswith("dubbarr:"), "waits for Dubbarr instead of asking again")
    n = len(D["strip"])
    engine.refresh_item("sonarr", 1)
    drain()
    check(len(D["strip"]) == n, "not asked twice")

    # Keep everything: nothing removed
    D["features"] = []
    peer._info["t"] = 0
    c.post("/api/settings", headers=H, json={"subs_only_mine": False})
    db.x("UPDATE files SET tidy_sig=NULL WHERE app='sonarr' AND file_id=105")
    c.post("/api/files/check", headers=H, json={"app": "sonarr", "ids": [105]})
    drain()
    check([t["lang"] for t in M.probe(eps[5])["subs"]] == ["eng", "spa"], "Keep everything leaves the tracks alone")
    check(c.get("/api/peer/subs_policy", headers={"X-Api-Key": key}).json()["keep_all"] is True, "policy says keep all")

    # "Remove other subtitles" button: only the one that checked out stays, untagged included
    mux([(truth, "eng", ""), (spa, "und", ""), (truth, "eng", "English SDH")])
    c.post("/api/files/check", headers=H, json={"app": "sonarr", "ids": [105]})
    drain()
    check(fstat(5)["status"] == "in_sync" and fstat(5)["extras"] == 1,
          f"button test: English checked out, 1 other subtitle counted (SDH kept) -> {fstat(5)['extras']}")
    r = c.post("/api/files/cleanup", headers=H, json={"app": "sonarr", "ids": [105]})
    drain()
    left = [(t["lang"], t["sdh"]) for t in M.probe(eps[5])["subs"]]
    check(r.status_code == 200 and left == [("eng", False), ("eng", True)],
          f"Remove other subtitles keeps the checked one and English SDH -> {left}")
    settings.set("keep_sdh_forced", False)
    c.post("/api/files/cleanup", headers=H, json={"app": "sonarr", "ids": [105]})
    drain()
    left = [(t["lang"], t["sdh"]) for t in M.probe(eps[5])["subs"]]
    check(left == [("eng", False)], f"with Keep SDH off, only the checked one stays -> {left}")
    settings.set("keep_sdh_forced", True)
    sdh = stem[5] + ".en.sdh.srt"
    with open(sdh, "w") as fh:
        fh.write(fixtures.srt(truth))
    from app import writer as WRS
    WRS.remove_sidecar("sonarr", 1, 105, sdh, "English SDH subtitle file (x)")
    settings.set("_sdh_restored_v", 0)
    check(engine.restore_removed_sdh() == 1 and os.path.isfile(sdh), "SDH files the button removed are put back")
    os.remove(sdh)
    check(fstat(5)["extras"] == 0, "after it, nothing else is counted")
    page = c.get("/item/sonarr/1").text
    db.x("UPDATE files SET extras=0 WHERE app='sonarr'")
    page = c.get("/item/sonarr/1").text
    check("Remove other subtitles" not in page, "no other subtitles anywhere: no button, no number")
    db.x("UPDATE files SET extras=3 WHERE app='sonarr' AND file_id=105")
    page = c.get("/item/sonarr/1").text
    check("Remove other subtitles (3)" in page, "the number is how many other subtitles there are, not episodes")

    # a re-timed embedded subtitle: the file Subarr wrote is the good one, the bad track is the extra
    mux([([(s_ - 1.5, e_ - 1.5, t_) for s_, e_, t_ in truth if s_ > 2], "eng", ""), (spa, "spa", "")])
    c.post("/api/files/check", headers=H, json={"app": "sonarr", "ids": [105]})
    drain()
    c.post("/api/files/fix", headers=H, json={"app": "sonarr", "ids": [105]})
    drain()
    f5 = fstat(5)
    src5 = db.jload(f5["source"], {}) or {}
    written = src5.get("written") or src5.get("path")
    check(f5["status"] in ("fixed", "in_sync") and written and written.endswith(".en.srt") and os.path.isfile(written),
          f"E05 re-timed into a file -> {f5['status']}: {f5['detail']} | {f5['source']}")
    c.post("/api/files/cleanup", headers=H, json={"app": "sonarr", "ids": [105]})
    drain()
    left = [t["lang"] for t in M.probe(eps[5])["subs"]]
    check(os.path.isfile(written) and left == [],
          f"Remove other subtitles keeps Subarr's re-timed file and removes the bad track -> file kept "
          f"{os.path.isfile(written)}, tracks left {left}")

    # the plan itself: status fixed, source = the embedded track it came from + the file it wrote
    mux([([(s_ - 1.5, e_ - 1.5, t_) for s_, e_, t_ in truth if s_ > 2], "eng", ""), (spa, "spa", "")])
    with open(written, "w") as fh:
        fh.write(fixtures.srt(truth))
    row = dict(fstat(5), status="fixed",
               source=json.dumps({"kind": "embedded", "n": 0, "lang": "eng", "written": written}))
    emb, side = engine.tidy_plan(row, eps[5], everything=True)
    check([t["lang"] for t, _ in emb] == ["eng", "spa"] and side == [],
          f"fixed from a track: the bad track goes, the written file stays -> {[t['lang'] for t, _ in emb]}, {side}")
    emb, side = engine.tidy_plan(row, eps[5])
    check([t["lang"] for t, _ in emb] == ["spa", "eng"] and side == [],
          f"automatic clean-up agrees -> {[t['lang'] for t, _ in emb]}, {side}")

    # repair: a written file that an older version moved to the backup comes back
    from app import writer as W
    db.x("UPDATE files SET source=? WHERE app='sonarr' AND file_id=105", (json.dumps({**src5, "written": written}),))
    W.remove_sidecar("sonarr", 1, 105, written, "test")
    check(not os.path.isfile(written), "simulated old bug: Subarr's own file moved away")
    n = engine.repair_removed_written()
    check(n == 1 and os.path.isfile(written), "repair puts it back")

    # automatic: two English files next to the video -> the one that checked out stays
    c.post("/api/settings", headers=H, json={"subs_only_mine": True})
    mux([(truth, "eng", "")])
    for ext in (".en.srt", ".eng.srt"):
        with open(stem[5] + ext, "w") as fh:
            fh.write(fixtures.srt(truth))
    c.post("/api/files/check", headers=H, json={"app": "sonarr", "ids": [105]})
    drain()
    side = sorted(fn for fn in os.listdir(SHOW) if fn.startswith("Test Show - S01E05") and fn.endswith(".srt"))
    emb = [t["lang"] for t in M.probe(eps[5])["subs"]]
    check(fstat(5)["status"] == "in_sync" and len(side) == 1 and emb == [],
          f"duplicate English files and track removed once one checked out -> files {side}, tracks {emb}")
    c.post("/api/settings", headers=H, json={"subs_only_mine": False})

    # ---- Tasks page: see, edit and cancel what's queued
    drain()
    c.post("/api/files/generate", headers=H, json={"app": "sonarr", "ids": [102, 103]})
    engine.enqueue("check", "sonarr", 104)
    st = c.get("/api/tasks", headers=H).json()
    lanes = {l["lane"]: l for l in st["lanes"]}
    gens = [j for j in lanes["urgent"]["jobs"] if j["gen"]]
    check(st["queued"] == 3 and len(gens) == 2 and "Test Show S01E02" in gens[0]["label"],
          f"Tasks lists what's queued -> {[j['label'] for l in st['lanes'] for j in l['jobs']]}")
    page = c.get("/tasks").text
    check(page.count("Cancel</button>") == 3 and "Run next" in page and "Model ▾" in page, "Tasks page renders")
    r = c.post("/api/tasks/model", headers=H, json={"id": gens[1]["id"], "model": "large-v3"})
    st = c.get("/api/tasks", headers=H).json()
    m = [j["model"] for l in st["lanes"] for j in l["jobs"] if j["id"] == gens[1]["id"]]
    check(r.status_code == 200 and m == ["large-v3"], f"a waiting generation's model can be changed -> {m}")
    chk = lanes["light"]["jobs"][0]
    c.post("/api/tasks/next", headers=H, json={"id": chk["id"]})
    st = c.get("/api/tasks", headers=H).json()
    check(st["lanes"][0]["jobs"][0]["id"] == chk["id"], "Run next puts a check at the front")
    c.post("/api/tasks/cancel", headers=H, json={"ids": [gens[0]["id"]]})
    f2 = fstat(2)
    check(engine.queue_size() == 2 and f2["status"] in ("bad", "missing"),
          f"cancelling a generation puts the file back -> {f2['status']}")
    c.post("/api/tasks/cancel", headers=H, json={"kind": "check"})
    check(engine.queue_size() == 1, "cancel all of one kind")
    c.post("/api/tasks/cancel", headers=H, json={"all": True})
    check(engine.queue_size() == 0 and fstat(3)["status"] in ("bad", "missing"), "Cancel all empties the queue")
    # Stop: the running check stops at its next audio clip
    from app.engine import Cancelled
    calls = []
    real = engine.job_check_now

    def slow_check(app, fid, *a):
        calls.append(fid)
        engine.stop_current()
        engine.clip_fn(eps[1], 0)(10, 5)   # the next step sees the Stop

    engine.job_check_now = slow_check
    engine.run_job(("check_now", "sonarr", 101))
    engine.job_check_now = real
    stopped = db.q1("SELECT title FROM activity ORDER BY id DESC LIMIT 1")["title"]
    check(calls == [101] and stopped == "Stopped by you" and engine.current is None and not engine.stopping,
          f"Stop ends the running task -> {stopped}")
    check(issubclass(Cancelled, BaseException) and not issubclass(Cancelled, Exception), "Stop isn't swallowed")

    # ---- capitals: names learned from the show's subtitles fix a generated one (once, restorable)
    db.x("UPDATE files SET names=? WHERE app='sonarr' AND file_id IN (101, 102)", (json.dumps(["Stan", "Francine"]),))
    check(engine.show_names("sonarr", 1)[:2] == ["Stan", "Francine"] or set(engine.show_names("sonarr", 1)) >= {"Stan", "Francine"},
          f"names learned across episodes -> {engine.show_names('sonarr', 1)}")
    gpath = stem[6] + ".en.srt"
    with open(gpath, "w") as fh:
        fh.write("1\n00:00:01,000 --> 00:00:02,000\nstan, i think francine's home.\n")
    keep6 = fstat(6)
    db.x("UPDATE files SET status='generated', source=? WHERE app='sonarr' AND file_id=106",
         (json.dumps({"kind": "generated", "written": gpath}),))
    settings.set("_recase_v", 0)
    n = engine.recase_generated()
    with open(gpath) as fh:
        txt = fh.read()
    check(n == 1 and "Stan, I think Francine's home." in txt, f"generated subtitle capitalised -> {txt!r}")
    os.remove(gpath)
    db.x("UPDATE files SET status=?, source=? WHERE app='sonarr' AND file_id=106", (keep6["status"], keep6["source"]))

    # ---- fine-tune an existing generated subtitle whose lines are a little late
    gpath = stem[1] + ".en.srt"
    keep1 = fstat(1)
    with open(gpath, "w") as fh:
        fh.write(fixtures.srt([(s_ + .3, e_ + .3, t_) for s_, e_, t_ in truth]))
    db.x("UPDATE files SET status='generated', source=? WHERE app='sonarr' AND file_id=101",
         (json.dumps({"kind": "generated", "written": gpath, "audio_n": 0}),))
    engine.job_refine_file("sonarr", 101)
    ch = db.q1("SELECT kind FROM changes WHERE app='sonarr' AND file_id=101 ORDER BY id DESC LIMIT 1")
    got = subs_mod.load(gpath).cues
    late = sorted(c.start - s_ for c, (s_, _, _) in zip(got, truth))
    check(ch and ch["kind"] == "refine" and late[len(late) // 2] < .2,
          f"fine-tuning moved late lines back onto the speech (median {late[len(late) // 2]:+.2f}s)")
    n0 = db.q1("SELECT COUNT(*) n FROM changes WHERE kind='refine'")["n"]
    engine.job_refine_file("sonarr", 101)
    check(db.q1("SELECT COUNT(*) n FROM changes WHERE kind='refine'")["n"] == n0, "only once per file")
    r = c.post("/api/files/deep", headers=H, json={"app": "sonarr", "ids": [104]})
    check(r.status_code == 200 and any(j[0] == "check_deep" for _, j in engine.lanes["urgent"]), "Check thoroughly is queued")
    engine.cancel()
    engine.job_check_deep("sonarr", 104)
    nw = len((db.jload(fstat(4)["verdict"], {}) or {}).get("windows") or [])
    check(nw >= 12, f"Check thoroughly looks at many more spots -> {nw}")
    page = c.get("/item/sonarr/1").text
    check("Check thoroughly" in page and 'class="gapchart"' in page, "episode page: Check thoroughly and the gap chart")
    os.remove(gpath)
    db.x("UPDATE files SET status=?, source=? WHERE app='sonarr' AND file_id=101", (keep1["status"], keep1["source"]))

    # ---- Backups: see how much room they take, clear them
    u = c.get("/api/backups", headers=H).json()
    check(u["subtitles"]["n"] > 0 and u["folders"] > 0, f"backups counted -> {u}")
    check("Clear all backups" in c.get("/settings").text, "Settings has the Clear backups buttons")
    r = c.post("/api/backups/clear", headers=H, json={"what": "videos"})
    u2 = c.get("/api/backups", headers=H).json()
    check(r.status_code == 200 and u2["videos"]["n"] == 0 and u2["subtitles"]["n"] == u["subtitles"]["n"],
          f"Clear video backups leaves subtitle backups -> {u2}")
    r = c.post("/api/backups/clear", headers=H, json={"what": "all"})
    u3 = c.get("/api/backups", headers=H).json()
    active = db.q1("SELECT COUNT(*) n FROM changes WHERE status='active'")["n"]
    check(u3["subtitles"]["n"] == 0 and u3["videos"]["n"] == 0 and active == 0 and r.json()["deleted"] > 0,
          f"Clear all backups empties them and Restore is turned off -> {u3}, active={active}")

shutil.rmtree(MEDIA, ignore_errors=True)
shutil.rmtree(CFG, ignore_errors=True)
print("ALL PASSED" if ok else "SOME TESTS FAILED")
sys.exit(0 if ok else 1)
