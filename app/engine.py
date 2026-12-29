"""The worker: syncs the library from Sonarr/Radarr, checks subtitles, re-times or generates them.

One job runs at a time. Urgent jobs (buttons) go first, then checks, then full generations (which can be
limited to quiet hours).
"""
import hashlib
import json
import logging
import os
import collections
import itertools
import re
import threading
import time
from datetime import datetime

from . import (arr, asr, bazarr, db, generate, languages, media, notify, pathfind, peer, plex, refine, settings, subs,
               sync, vocab, writer)

log = logging.getLogger("subarr.engine")
DAY = 86400

OK_STATES = ("in_sync", "fixed", "generated", "trusted", "replaced")
BAD_STATES = ("out_of_sync", "bad", "missing")
UNSURE_STATES = ("review", "image_only", "error")


def now():
    return time.time()


def release_memory():
    """Hand memory freed by a job back to the system (Python and glibc keep it otherwise, so the container
    looks as big as its biggest job ever was)."""
    import gc
    gc.collect()
    try:
        import ctypes
        ctypes.CDLL("libc.so.6").malloc_trim(0)
    except Exception:  # noqa: BLE001 - not glibc: nothing to do
        pass


THOROUGH = threading.local()   # set while a "Check thoroughly" runs


def cfg(model=None):
    deep = getattr(THOROUGH, "on", False)
    clips = int(settings.get("check_clips") or 5)
    return sync.Config(clips=max(clips, 18) if deep else clips,
                       min_clips=max(int(settings.get("min_clips") or 3), 6) if deep else int(settings.get("min_clips") or 3),
                       clip_seconds=int(settings.get("clip_seconds") or 30),
                       tolerance=float(settings.get("sync_tolerance") or 0.35),
                       skip_edges=int(settings.get("skip_edges_sec") or 120),
                       model=model or settings.get("check_model") or "small")


def local_sig(path):
    """Changes when the video or any subtitle next to it changes (e.g. Bazarr downloaded a new one)."""
    try:
        st = os.stat(path)
    except OSError:
        return None
    parts = [f"{st.st_size}:{int(st.st_mtime)}"]
    for s in sorted(media.sidecars(path), key=lambda x: x["path"]):
        try:
            ss = os.stat(s["path"])
            parts.append(f"{os.path.basename(s['path'])}:{ss.st_size}:{int(ss.st_mtime)}")
        except OSError:
            pass
    return hashlib.sha1("|".join(parts).encode()).hexdigest()[:16]


def ep_label(eps):
    eps = sorted(eps, key=lambda e: (e.get("seasonNumber", 0), e.get("episodeNumber", 0)))
    if not eps:
        return "?"
    s, a = eps[0].get("seasonNumber", 0), eps[0].get("episodeNumber", 0)
    lab = f"S{s:02d}E{a:02d}"
    if len(eps) > 1:
        lab += f"-E{eps[-1].get('episodeNumber', 0):02d}"
    return lab


JOB_NAMES = {"full_scan": "Sync library", "sync_item": "Sync", "survey_item": "Check (report)", "check": "Check",
             "check_once": "Check (report)", "check_now": "Check", "fix_now": "Fix", "generate": "Generate",
             "generate_now": "Generate", "bazarr_now": "Try Bazarr", "bazarr": "Try Bazarr", "restore": "Restore",
             "tidy": "Tidy subtitles", "tidy_now": "Remove other subtitles",
             "check_deep": "Check thoroughly", "refine_file": "Fine-tune line timing"}


def job_text(job):
    """'Generate Futurama S01E02' etc."""
    if not job:
        return ""
    lab = JOB_NAMES.get(job[0], job[0].replace("_", " ").capitalize())
    if job[0] == "full_scan":
        return lab
    if job[0] in ("sync_item", "survey_item") and len(job) >= 3:
        it = db.q1("SELECT title FROM items WHERE app=? AND item_id=?", (job[1], job[2]))
        return f"{lab} {it['title']}" if it else lab
    if len(job) >= 3:
        f = db.q1("SELECT f.label, i.title, f.app FROM files f JOIN items i ON i.app=f.app AND i.item_id=f.item_id "
                  "WHERE f.app=? AND f.file_id=?", (job[1], job[2]))
        if f:
            lab += f" {f['title']}" + (f" {f['label']}" if f["app"] == "sonarr" else "")
    return lab


class Cancelled(BaseException):
    """You pressed Stop on the running task. A BaseException so the many "never fail on this" handlers
    (except Exception) don't swallow it."""


class Engine:
    LANES = ("urgent", "sync", "light", "heavy")

    def __init__(self):
        self.lanes = {n: collections.deque() for n in self.LANES}   # of (id, job)
        self.pending = set()
        self.pending_lock = threading.Lock()
        self._ids = itertools.count(1)
        self.current = None
        self.current_since = 0.0
        self.stopping = False
        self.started = False
        self.next_full_scan = 0
        self.paused = False
        self.nodub = {}   # app -> {file_id}: Dubbarr found no audio in your language: subtitles matter most here

    # ------------------------------------------------------------- queue
    def start(self):
        if self.started:
            return
        self.started = True
        threading.Thread(target=self._worker, daemon=True, name="subarr-worker").start()
        threading.Thread(target=self._scheduler, daemon=True, name="subarr-scheduler").start()
        threading.Thread(target=self._backfill_extras, daemon=True, name="subarr-extras").start()

    URGENT = ("check_deep", "tidy_now", "restore", "fix_now", "check_now", "generate_now", "sync_item", "bazarr_now")
    SYNC = ("full_scan", "survey_item")  # talking to Sonarr/Radarr is cheap: not limited by the schedule
    HEAVY = ("generate",)

    def lane_of(self, job):
        return ("urgent" if job[0] in self.URGENT else "sync" if job[0] in self.SYNC else
                "heavy" if job[0] in self.HEAVY else "light")

    def enqueue(self, *job):
        with self.pending_lock:
            if job in self.pending:
                return False
            self.pending.add(job)
            self.lanes[self.lane_of(job)].append((next(self._ids), job))
        return True

    def queue_size(self):
        return sum(len(d) for d in self.lanes.values())

    def waiting_for_schedule(self):
        """Work is queued but the schedule says not now."""
        t = datetime.now()
        L = self.lanes
        return (not self.paused and not L["urgent"] and not L["sync"] and
                ((bool(L["light"]) and not settings.checks_allowed(t)) or
                 (not L["light"] and bool(L["heavy"]) and not settings.generation_allowed(t))))

    def take(self, gates=None):
        """The next job whose lane may run now (None if none). Your clicks first, then syncs, checks, generation."""
        t = datetime.now()
        gates = gates or {"urgent": True, "sync": not self.paused,
                          "light": not self.paused and settings.checks_allowed(t),
                          "heavy": not self.paused and settings.generation_allowed(t)}
        with self.pending_lock:
            for name in self.LANES:
                if gates.get(name) and self.lanes[name]:
                    _, job = self.lanes[name].popleft()
                    self.pending.discard(job)
                    return job
        return None

    # ------------------------------------------------------------- the Tasks page: see, edit, cancel
    def snapshot(self, limit=200):
        """[(lane, [(id, job), ...first `limit`], total)] in the order they'll run."""
        with self.pending_lock:
            return [(n, list(itertools.islice(self.lanes[n], limit)), len(self.lanes[n])) for n in self.LANES]

    def kinds(self, lane):
        with self.pending_lock:
            return collections.Counter(job[0] for _, job in self.lanes[lane])

    def cancel(self, ids=None, lane=None, kind=None):
        """Drop waiting jobs: by id, or every job of a kind (in a lane), or a whole lane, or everything."""
        ids = set(ids or [])
        dropped = []
        with self.pending_lock:
            for name in self.LANES:
                if lane and name != lane:
                    continue
                keep = collections.deque()
                for jid, job in self.lanes[name]:
                    hit = jid in ids if ids else (kind is None or job[0] == kind)
                    (dropped if hit else keep).append((jid, job))
                self.lanes[name] = keep
            for _, job in dropped:
                self.pending.discard(job)
        for _, job in dropped:
            self.undo_queued_status(job)
        return len(dropped)

    def run_next(self, jid):
        """Move a waiting job to the very front: it runs next, whatever the schedule or pause."""
        with self.pending_lock:
            for name in self.LANES:
                for entry in self.lanes[name]:
                    if entry[0] == jid:
                        self.lanes[name].remove(entry)
                        self.lanes["urgent"].appendleft(entry)
                        return True
        return False

    def set_model(self, jid, model):
        """Change the Whisper model of a waiting generation."""
        with self.pending_lock:
            for name in self.LANES:
                d = self.lanes[name]
                for i, (eid, job) in enumerate(d):
                    if eid != jid:
                        continue
                    if job[0] == "generate":        # (app, file_id, manual, model, regen)
                        a = list(job[1:]) + [False, None, False][len(job) - 1:]
                        new = ("generate", a[0], a[1], a[2], model or None, a[4])
                    elif job[0] == "generate_now":  # (app, file_id, model, regen)
                        a = list(job[1:]) + [None, False][len(job) - 3:]
                        new = ("generate_now", a[0], a[1], model or None, a[3])
                    else:
                        return False
                    self.pending.discard(job)
                    self.pending.add(new)
                    d[i] = (eid, new)
                    return True
        return False

    def undo_queued_status(self, job):
        """A cancelled generation or Bazarr request: the file goes back to what it was waiting from."""
        if job[0] in ("generate", "generate_now", "bazarr_now") and len(job) >= 3:
            f = db.q1("SELECT status, verdict FROM files WHERE app=? AND file_id=?", (job[1], job[2]))
            if f and f["status"] in ("gen_queued", "bazarr_queued"):
                self._set(job[1], job[2], status="bad" if f["verdict"] else "missing",
                          detail="Cancelled by you on the Tasks page.")
                fi = db.q1("SELECT item_id FROM files WHERE app=? AND file_id=?", (job[1], job[2]))
                if fi:
                    self.refresh_item(job[1], fi["item_id"])

    def stop_current(self):
        """Stop the running task at its next step (a running Whisper is stopped right away)."""
        if self.current is None:
            return False
        self.stopping = True
        asr.backend.cancel()
        return True

    def checkpoint(self):
        if self.stopping:
            raise Cancelled()

    def _next_job(self):
        while True:
            job = self.take()
            if job is not None:
                return job
            time.sleep(1)

    def _worker(self):
        while True:
            job = self._next_job()
            self.run_job(job)

    def run_job(self, job):
        self.current, self.current_since, self.stopping = job, time.time(), False
        try:
            getattr(self, "job_" + job[0])(*job[1:])
        except (Cancelled, asr.Cancelled):
            self.undo_queued_status(job)
            db.log("info", "Stopped by you", job_text(job) + ". Anything it had already finished is kept.")
        except arr.ArrError as e:
            db.log("error", "Sonarr/Radarr error", str(e))
            log.warning("%s: %s", job, e)
        except Exception as e:  # noqa: BLE001 - never let the worker die
            log.exception("job %s failed", job)
            db.log("error", "Internal error", f"{job[0]}: {e.__class__.__name__}: {e}")
        finally:
            self.current, self.stopping = None, False
            release_memory()

    def _scheduler(self):
        time.sleep(5)
        # generations that were queued before a restart
        for r in db.q("SELECT app, file_id FROM files WHERE status='gen_queued'"):
            self.enqueue("generate", r["app"], r["file_id"])
        while True:
            try:
                waiting = db.q("SELECT app, file_id FROM files WHERE status IN ('bazarr_queued','bazarr_wait')")
                if waiting and self.bazarr_downloads_today() < int(settings.get("bazarr_daily_limit") or 20):
                    for r in waiting:
                        self.enqueue("bazarr", r["app"], r["file_id"], bool(settings.get("auto_generate_bad")))
                interval = max(15, int(settings.get("scan_interval_min") or 360)) * 60
                if now() >= self.next_full_scan:
                    self.next_full_scan = now() + interval
                    self.enqueue("full_scan")
                if now() - float(settings.get("last_backup") or 0) > DAY:
                    db.backup()
                    settings.set("last_backup", now())
                    writer.cleanup(int(settings.get("backup_days") or 30), int(settings.get("video_backup_days") or 7))
            except Exception:  # noqa: BLE001
                log.exception("scheduler tick failed")
            time.sleep(60)

    # ------------------------------------------------------------- library
    def job_full_scan(self):
        for app in arr.configured_apps():
            self.sync_library(app)
            self.look_after_nodub(app)
            for it in db.q("SELECT item_id FROM items WHERE app=? AND enabled=1 ORDER BY sort_title", (app,)):
                try:
                    self.sync_files(app, it["item_id"])
                except arr.ArrError as e:
                    log.warning("sync of %s %s failed: %s", app, it["item_id"], e)

    def look_after_nodub(self, app):
        """Files Dubbarr found with no audio in your language rely on their subtitles: check those first,
        monitored or not (setting: dubbarr_nodub)."""
        if not (peer.configured() and settings.get("dubbarr_nodub")):
            self.nodub[app] = set()
            return
        data = peer.get_json("/api/peer/nodub", {}, app=app)
        rows = data.get("files") or [] if isinstance(data, dict) else []
        self.nodub[app] = {int(r["file_id"]) for r in rows if r.get("file_id")}
        by_item = {}
        for r in rows:
            if r.get("file_id") and r.get("item_id"):
                by_item.setdefault(int(r["item_id"]), set()).add(int(r["file_id"]))
        for item_id, fids in by_item.items():
            if not db.q1("SELECT 1 FROM items WHERE app=? AND item_id=?", (app, item_id)):
                continue
            try:
                self.sync_files(app, item_id)
            except arr.ArrError:
                continue
            for fid in fids:
                row = db.q1("SELECT * FROM files WHERE app=? AND file_id=?", (app, fid))
                if not row or row["status"] in ("ignored", "gen_queued", "bazarr_queued", "bazarr_wait"):
                    continue
                sig = local_sig(settings.map_path(row["path"]))
                only_reported = "Not monitored, so nothing was changed" in (row["detail"] or "") or \
                    (row["status"] == "missing" and settings.get("auto_generate_missing"))
                if sig and (row["status"] == "unchecked" or row["sig"] != sig or only_reported):
                    self.enqueue("check_once", app, fid)

    def sync_library(self, app):
        c = arr.client(app)
        seen = set()
        try:
            tag_names = {t["id"]: t.get("label") or "" for t in c.tags()}
        except Exception:  # noqa: BLE001 - tags are only a hint for anime detection
            tag_names = {}
        for it in c.items():
            iid = it["id"]
            seen.add(iid)
            imgs = {i.get("coverType"): i.get("remoteUrl") or i.get("url") for i in it.get("images") or []}
            meta = {"overview": it.get("overview") or "", "network": it.get("network") or it.get("studio") or "",
                    "genres": it.get("genres") or [], "series_type": it.get("seriesType") or "",
                    "original_language": (it.get("originalLanguage") or {}).get("name") or "",
                    "tags": [tag_names[t] for t in it.get("tags") or [] if tag_names.get(t)],
                    "has_poster": bool(imgs.get("poster")), "has_fanart": bool(imgs.get("fanart"))}
            files = (it.get("statistics") or {}).get("episodeFileCount") if app == "sonarr" else \
                (1 if it.get("hasFile") else 0)
            db.x("INSERT INTO items (app, item_id, title, sort_title, year, path, meta, file_count, last_sync, enabled) "
                 "VALUES (?,?,?,?,?,?,?,?,?,?) ON CONFLICT(app, item_id) DO UPDATE SET title=excluded.title, "
                 "sort_title=excluded.sort_title, year=excluded.year, path=excluded.path, meta=excluded.meta, "
                 "file_count=excluded.file_count, last_sync=excluded.last_sync",
                 (app, iid, it.get("title"), it.get("sortTitle") or it.get("title"), it.get("year"), it.get("path"),
                  json.dumps(meta), files or 0, now(), 1 if settings.get("monitor_new") else 0))
        try:
            pathfind.auto_map(app)
        except Exception:  # noqa: BLE001 - a guess that fails must not stop the sync
            log.exception("automatic path mapping failed")
        for r in db.q("SELECT item_id FROM items WHERE app=?", (app,)):
            if r["item_id"] not in seen:
                db.x("DELETE FROM items WHERE app=? AND item_id=?", (app, r["item_id"]))
                db.x("DELETE FROM files WHERE app=? AND item_id=?", (app, r["item_id"]))

    def job_sync_item(self, app, item_id):
        if not db.q1("SELECT 1 FROM items WHERE app=? AND item_id=?", (app, item_id)):
            self.sync_library(app)
        self.sync_files(app, item_id)

    def sync_files(self, app, item_id):
        """Pull the item's files from Sonarr/Radarr; queue a check for anything new or changed."""
        item = db.q1("SELECT * FROM items WHERE app=? AND item_id=?", (app, item_id))
        if not item:
            return
        c = arr.client(app)
        files = c.files(item_id)
        eps = {}
        if app == "sonarr":
            for e in c.episodes(item_id):
                if e.get("episodeFileId"):
                    eps.setdefault(e["episodeFileId"], []).append(e)
        seen = set()
        for f in files:
            fid = f["id"]
            seen.add(fid)
            fe = eps.get(fid, [])
            label = ep_label(fe) if app == "sonarr" else "Movie"
            mi = f.get("mediaInfo") or {}
            season = fe[0].get("seasonNumber") if fe else f.get("seasonNumber")
            episode = min((e.get("episodeNumber", 0) for e in fe), default=0)
            row = db.q1("SELECT * FROM files WHERE app=? AND file_id=?", (app, fid))
            ep_ids = json.dumps(sorted(e["id"] for e in fe if e.get("id")))
            ep_title = " / ".join(e.get("title") or "" for e in fe if e.get("title"))[:300]
            db.x("INSERT INTO files (app, file_id, item_id, label, season, episode, path, size, audio, arr_subs, updated_at, "
                 "ep_ids, ep_title) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?) ON CONFLICT(app, file_id) DO UPDATE SET "
                 "label=excluded.label, season=excluded.season, episode=excluded.episode, path=excluded.path, "
                 "size=excluded.size, audio=excluded.audio, arr_subs=excluded.arr_subs, ep_ids=excluded.ep_ids, "
                 "ep_title=excluded.ep_title",
                 (app, fid, item_id, label, season, episode, f.get("path"), f.get("size"),
                  mi.get("audioLanguages") or "", mi.get("subtitles") or "", now(), ep_ids, ep_title))
            if item["enabled"] and (not row or row["status"] not in ("ignored", "gen_queued", "bazarr_queued", "bazarr_wait")):
                sig = local_sig(settings.map_path(f.get("path")))
                if sig is None:
                    if not row or row["status"] != "error":
                        self._set(app, fid, status="error", detail=self._missing_file_msg(f.get("path")))
                elif not row or row["sig"] != sig or row["status"] == "unchecked":
                    self.enqueue("check", app, fid)
        for r in db.q("SELECT file_id FROM files WHERE app=? AND item_id=?", (app, item_id)):
            if r["file_id"] not in seen:
                db.x("DELETE FROM files WHERE app=? AND file_id=?", (app, r["file_id"]))
        self.refresh_item(app, item_id)

    @staticmethod
    def _missing_file_msg(path):
        local = settings.map_path(path)
        return (f"Subarr can't see the file. Sonarr/Radarr say {path}" +
                (f", which is {local} in Subarr" if local != path else "") +
                ". Subarr tries to find the right folder by itself on each library sync; if it can't, mount your media "
                "at the same path Sonarr/Radarr use, or add a path mapping in Settings (e.g. /tv=/media/tv).")

    def refresh_item(self, app, item_id):
        rows = db.q("SELECT status FROM files WHERE app=? AND item_id=?", (app, item_id))
        counts = {}
        for r in rows:
            counts[r["status"]] = counts.get(r["status"], 0) + 1
        st = {r["status"] for r in rows}
        state = ("red" if st & set(BAD_STATES) else "yellow" if st & set(UNSURE_STATES + ("gen_queued",)) else
                 "green" if st and st <= set(OK_STATES + ("ignored",)) else "none")
        if st == {"unchecked"} or not st:
            state = "none"
        db.x("UPDATE items SET summary=?, state=? WHERE app=? AND item_id=?",
             (json.dumps(counts), state, app, item_id))
        self.queue_tidy(app, item_id)

    def _set(self, app, file_id, **kw):
        kw["updated_at"] = now()
        cols = ", ".join(f"{k}=?" for k in kw)
        db.x(f"UPDATE files SET {cols} WHERE app=? AND file_id=?", (*kw.values(), app, file_id))
        if "status" in kw or "source" in kw:
            self.count_extras(app, file_id)

    # ------------------------------------------------------------- telling other apps
    _scan_due = {}
    _scan_lock = threading.Lock()

    def media_changed(self, app, f):
        """Subarr wrote or removed a subtitle: Plex/Jellyfin refresh the item, and Bazarr re-reads that show's
        subtitles (once per show, half a minute after the last change, so a bulk run is one scan)."""
        plex.refresh(f["path"])
        if not self.bazarr_on():
            return
        key = (app, f["item_id"])
        with self._scan_lock:
            first = key not in self._scan_due
            self._scan_due[key] = time.time() + 30
        if first:
            threading.Thread(target=self._bazarr_scan_later, args=key, daemon=True).start()

    def _bazarr_scan_later(self, app, item_id):
        while True:
            with self._scan_lock:
                wait = self._scan_due[(app, item_id)] - time.time()
                if wait <= 0:
                    del self._scan_due[(app, item_id)]
                    break
            time.sleep(min(wait, 5))
        try:
            bazarr.Bazarr().scan_disk(app, item_id)
        except Exception as e:  # noqa: BLE001 - only a courtesy
            log.info("Bazarr scan for %s %s didn't work: %s", app, item_id, e)

    def rename_tagged_files(self):
        """Up to 0.15, Subarr could add an extra word to the files it wrote (Show.en.Subarr.srt). Bazarr then
        thinks the subtitle is missing. Once: rename them to Show.en.srt, keeping the one Subarr verified."""
        tag = (settings.get("output_tag") or "").strip()
        if not tag:
            return 0
        pat = re.compile(r"^\.([A-Za-z]{2,3}(?:-[A-Za-z]{2})?)\." + re.escape(tag) + r"\.(srt|ass|ssa|vtt)$", re.I)
        renamed, items = 0, set()
        for f in db.q("SELECT * FROM files"):
            local = settings.map_path(f["path"])
            folder, stem = os.path.dirname(local), os.path.splitext(os.path.basename(local))[0]
            try:
                names = os.listdir(folder)
            except OSError:
                continue
            src = db.jload(f.get("source"), {}) or {}
            for name in names:
                if not name.startswith(stem + "."):
                    continue
                m = pat.match(name[len(stem):])
                if not m:
                    continue
                old = os.path.join(folder, name)
                new = os.path.join(folder, f"{stem}.{m.group(1)}.{m.group(2)}")
                try:
                    if os.path.exists(new):
                        with open(old, "rb") as a, open(new, "rb") as b:
                            same = a.read() == b.read()
                        if same:
                            writer.backup(old)          # an identical copy: keep just one
                            old = None
                        else:                           # the tagged one is Subarr's: it wins, the other is kept
                            writer.remove_sidecar(f["app"], f["item_id"], f["file_id"], new,
                                                  "replaced by Subarr's own subtitle when it dropped the extra name")
                    if old:
                        os.rename(old, new)
                except OSError as e:
                    log.warning("couldn't rename %s: %s", name, e)
                    continue
                renamed += 1
                items.add((f["app"], f["item_id"]))
                old_full = os.path.join(folder, name)
                changed = False
                for k in ("written", "path"):
                    if src.get(k) and os.path.realpath(src[k]) == os.path.realpath(old_full):
                        src[k], changed = new, True
                if changed:
                    db.x("UPDATE files SET source=? WHERE app=? AND file_id=?", (json.dumps(src), f["app"], f["file_id"]))
                db.x("UPDATE changes SET path=? WHERE path=?", (new, old_full))
        settings.set("output_tag", "")
        if renamed:
            db.log("info", f"Renamed {renamed} subtitle file(s) to the standard name",
                   f"Files like Show.en.{tag}.srt are now Show.en.srt, so Bazarr and players recognise them. "
                   "Bazarr was asked to re-read those shows.")
            if self.bazarr_on():
                for app, item_id in items:
                    try:
                        bazarr.Bazarr().scan_disk(app, item_id)
                    except Exception:  # noqa: BLE001
                        pass
        return renamed

    @staticmethod
    def needs_cleaning(text):
        return "\\h" in text or "\\N" in text or re.search(r"\{\\(?!an[1-9]\})", text) is not None

    def clean_codes(self, app, file_id, path=None):
        """An SRT/VTT file with ASS codes left in it (\\h, \\N, {\\i1}): most players show them as text.
        Rewrite it clean (timing and words unchanged); the original is kept for Restore. True if it changed."""
        if settings.get("dry_run") or not settings.get("clean_codes"):
            return False
        f = db.q1("SELECT * FROM files WHERE app=? AND file_id=?", (app, file_id))
        if not f:
            return False
        src = db.jload(f["source"], {}) or {}
        path = path or src.get("written") or (src.get("path") if src.get("kind") == "sidecar" else None)
        if not path or not path.lower().endswith((".srt", ".vtt")) or not os.path.isfile(path):
            return False
        try:
            with open(path, encoding="utf-8", errors="replace") as fh:
                text = fh.read()
            if not self.needs_cleaning(text):
                return False
            sub = subs.parse(text, "vtt" if path.lower().endswith(".vtt") else "srt")
            new = sub.dumps()
            if new == text:
                return False
            writer.save(app, f["item_id"], file_id, "clean", path, new,
                        extra={"why": "removed formatting codes players show as text"})
        except Exception as e:  # noqa: BLE001
            log.warning("couldn't clean %s: %s", path, e)
            return False
        # a cleaned subtitle isn't a new one: keep the verdict, don't check again
        db.x("UPDATE files SET sig=? WHERE app=? AND file_id=?", (local_sig(settings.map_path(f["path"])), app, file_id))
        return True

    def clean_written_srt(self):
        """Once: subtitle files Subarr checked or wrote before 0.16.2 may have ASS codes left in them (\\h shown
        as text in most players). Clean them; timing and words unchanged, originals kept for Restore."""
        if settings.get("_srt_cleaned_v") == 2:
            return 0
        n = 0
        for f in db.q("SELECT app, file_id FROM files WHERE source LIKE '%sidecar%' OR source LIKE '%written%'"):
            if self.clean_codes(f["app"], f["file_id"]):
                n += 1
        settings.set("_srt_cleaned_v", 2)
        if n:
            db.log("info", f"Cleaned up {n} subtitle file(s)", "Removed leftover formatting codes (like \\h) that "
                   "players showed as text. Timing and words are unchanged; each original can be restored.")
        return n

    def queue_refine_existing(self):
        """Once (0.19): fine-tune the line timing of subtitles Subarr already re-timed or generated. Queued as
        background work, so it follows the check hours and shows on the Tasks page."""
        if settings.get("_refine_v") == 1 or not settings.get("refine_lines"):
            return 0
        n = 0
        for f in db.q("SELECT app, file_id, source FROM files WHERE status IN ('fixed', 'generated')"):
            if (db.jload(f["source"], {}) or {}).get("written"):
                n += bool(self.enqueue("refine_file", f["app"], f["file_id"]))
        settings.set("_refine_v", 1)
        if n:
            db.log("info", f"Queued {n} subtitle(s) for line fine-tuning",
                   "Subtitles Subarr re-timed or generated before 0.19 get each line moved onto the speech, in the "
                   "background during your check hours. See Tasks to pause or cancel.")
        return n

    def job_refine_file(self, app, file_id):
        """Fine-tune one subtitle Subarr wrote earlier (restorable)."""
        f = db.q1("SELECT * FROM files WHERE app=? AND file_id=?", (app, file_id))
        if not f or f["status"] not in ("fixed", "generated") or settings.get("dry_run"):
            return
        src = db.jload(f["source"], {}) or {}
        path = src.get("written")
        if not path or not os.path.isfile(path) or db.q1(
                "SELECT 1 FROM changes WHERE app=? AND file_id=? AND kind='refine' AND path=?", (app, file_id, path)):
            return
        local = settings.map_path(f["path"])
        audio_n = src.get("audio_n")
        if audio_n is None:
            info = media.probe(local)
            target = languages.primary()
            tracks = (info or {}).get("audio") or []
            audio_n = next((a["n"] for a in tracks if a["lang"] == target), tracks[0]["n"] if tracks else 0)
        sub = subs.load(path)
        new, note = self.fine_tune(local, audio_n, sub)
        if new is None:
            return
        writer.save(app, f["item_id"], file_id, "refine", path, new.dumps(), extra={"why": note.strip()})
        db.x("UPDATE files SET sig=? WHERE app=? AND file_id=?", (local_sig(local), app, file_id))
        it = db.q1("SELECT title FROM items WHERE app=? AND item_id=?", (app, f["item_id"])) or {}
        db.log("fixed", f"Fine-tuned {it.get('title', '?')} {f['label'] if app == 'sonarr' else ''}".strip(),
               note.strip() + " Restore puts the previous timing back.", app, f["item_id"], file_id)
        self.media_changed(app, f)

    def restore_removed_sdh(self):
        """Once (0.18.1): "Remove other subtitles" used to remove your language's SDH and forced subtitle files
        too. Put back the ones still in the backup folder, unless that episode already has one."""
        if settings.get("_sdh_restored_v") == 1:
            return 0
        target = languages.name(languages.primary())
        n = 0
        for ch in db.q("SELECT * FROM changes WHERE kind='remove_sidecar' AND status='active' ORDER BY id DESC"):
            why = (db.jload(ch["extra"], {}) or {}).get("why") or ""
            if why.startswith("extra ") or not (why.startswith(f"{target} SDH") or why.startswith(f"{target} forced")):
                continue
            if os.path.exists(ch["path"]):
                continue
            try:
                writer.restore(ch["id"])
                n += 1
            except Exception as e:  # noqa: BLE001
                log.warning("couldn't put back %s: %s", ch["path"], e)
        settings.set("_sdh_restored_v", 1)
        if n:
            db.log("info", f"Put back {n} SDH/forced subtitle file(s)",
                   "Remove other subtitles now keeps your language's SDH and forced subtitles. The files it had "
                   "removed were still in the backup folder and are back next to their videos.")
        return n

    def repair_removed_written(self):
        """0.13-0.15 bug: clean-up could treat the subtitle Subarr wrote (re-timed etc.) as an extra and move it
        to the backup folder, keeping the bad track it replaced. Put those files back and tidy again."""
        n = 0
        for ch in db.q("SELECT * FROM changes WHERE kind='remove_sidecar' AND status='active'"):
            f = db.q1("SELECT * FROM files WHERE app=? AND file_id=?", (ch["app"], ch["file_id"]))
            src = db.jload((f or {}).get("source"), {}) or {}
            if not f or not src.get("written") or os.path.realpath(ch["path"]) != os.path.realpath(src["written"]):
                continue
            if os.path.exists(ch["path"]):
                continue
            try:
                writer.restore(ch["id"])
            except Exception as e:  # noqa: BLE001
                log.warning("couldn't put back %s: %s", ch["path"], e)
                continue
            n += 1
            db.x("UPDATE files SET tidy_sig=NULL, extras=NULL WHERE app=? AND file_id=?", (ch["app"], ch["file_id"]))
            it = db.q1("SELECT title FROM items WHERE app=? AND item_id=?", (ch["app"], ch["item_id"])) or {}
            db.log("info", f"Put back Subarr's subtitle: {it.get('title', '?')} {f.get('label') or ''}".strip(),
                   f"Clean-up had moved {os.path.basename(ch['path'])} (the subtitle Subarr fixed or wrote) to the "
                   "backup folder by mistake. It's back next to the video.", ch["app"], ch["item_id"], ch["file_id"])
        if n:
            log.info("Put back %d subtitle file(s) that clean-up had removed by mistake", n)
        return n

    def _backfill_extras(self):
        """Files checked before Subarr counted other subtitles: count them once, slowly, in the background."""
        time.sleep(30)
        for fix in (self.rename_tagged_files, self.repair_removed_written, self.clean_written_srt,
                    self.learn_names_backfill, self.recase_generated, self.restore_removed_sdh,
                    self.queue_refine_existing):
            try:
                fix()
            except Exception:  # noqa: BLE001
                log.exception("%s failed", fix.__name__)
        if settings.get("_extras_counted_v") != 3:
            db.x("UPDATE files SET extras=NULL")   # counted by 0.15.0's rule: count again
            settings.set("_extras_counted_v", 3)
        marks = ",".join("?" * len(OK_STATES))
        for r in db.q(f"SELECT app, file_id FROM files WHERE extras IS NULL AND status IN ({marks})", OK_STATES):
            try:
                self.count_extras(r["app"], r["file_id"])
            except Exception:  # noqa: BLE001
                pass
            time.sleep(0.05)

    def count_extras(self, app, file_id):
        """How many subtitles besides the one that checked out (for the Remove other subtitles button).
        NULL when there's no subtitle that checked out."""
        f = db.q1("SELECT * FROM files WHERE app=? AND file_id=?", (app, file_id))
        n = None
        if f and f["status"] in OK_STATES:
            try:
                emb, side = self.tidy_plan(f, settings.map_path(f["path"]), everything=True)
                n = len(emb) + len(side)
            except Exception:  # noqa: BLE001 - only a button's label
                n = None
        db.x("UPDATE files SET extras=? WHERE app=? AND file_id=?", (n, app, file_id))

    # ------------------------------------------------------------- choosing what to check
    @staticmethod
    def dub_info(app, f):
        """What Dubbarr knows about this file (status, what each audio track really is), or {}."""
        if not peer.configured():
            return {}
        return peer.files(app, f["item_id"]).get(int(f["file_id"])) or {}

    def choose(self, local, dub=None):
        """Find the subtitle to check and the audio to check it against."""
        info = media.probe(local)
        if info and dub and isinstance(dub.get("audio"), list) and len(dub["audio"]) == len(info["audio"]):
            # Dubbarr listened to the tracks: trust that over the tags (mislabeled / untagged audio)
            for a, code in zip(info["audio"], dub["audio"]):
                code = languages.canonical(code or "")
                if languages.known(code):
                    a["lang"] = code
        if not info:
            return None, "Couldn't read the file with ffprobe."
        target = languages.primary()
        side = [s for s in media.sidecars(local) if settings.get("check_forced") or not s["forced"]]
        tagged = [s for s in side if s["lang"] == target]
        untagged = [s for s in side if not s["lang"]] if settings.get("assume_untagged_sidecar") else []
        pick = sorted(tagged, key=lambda s: (s["sdh"], len(s["tags"]))) or untagged
        src = None
        if pick:
            s = pick[0]
            src = {"kind": "sidecar", "path": s["path"], "fmt": "ass" if s["fmt"] in ("ass", "ssa") else s["fmt"],
                   "lang": s["lang"] or target, "others": [x["path"] for x in tagged + untagged if x is not s]}
        else:
            emb = [s for s in info["subs"] if s["lang"] == target and (settings.get("check_forced") or not s["forced"])]
            text = [s for s in emb if s["text"]]
            if text:
                s = sorted(text, key=lambda s: (s["sdh"], not s["default"]))[0]
                src = {"kind": "embedded", "n": s["n"], "codec": s["codec"],
                       "fmt": "ass" if s["codec"] in ("ass", "ssa") else "srt", "lang": target, "title": s["title"]}
            elif emb:
                s = sorted(emb, key=lambda s: (s["sdh"], not s["default"]))[0]
                src = {"kind": "image", "n": s["n"], "codec": s["codec"], "lang": target, "title": s["title"]}
        # audio: same language as the subtitle when there is one (text mode), else the main track (timing mode)
        tracks = info["audio"]
        if not tracks:
            return None, "The file has no audio track."
        same = [a for a in tracks if a["lang"] == target]
        main = next((a for a in tracks if a["default"]), tracks[0])
        order = []
        if same:
            order.append(same[0])
        if main not in order:
            order.append(main)
        return {"info": info, "source": src, "audio": order, "target": target}, None

    # ------------------------------------------------------------- anime
    @staticmethod
    def anime_reason(item):
        """Why this show/movie counts as anime ('' if it doesn't). Anime subtitles are usually translated from
        the Japanese, so an English dub's words won't match them even when the timing is perfect."""
        item = item or {}
        if item.get("anime") == 1:
            return "set to anime on this page"
        if item.get("anime") == 0 or not settings.get("anime_detect"):
            return ""
        meta = db.jload(item.get("meta"), {}) or {}
        if (meta.get("series_type") or "").lower() == "anime":
            return "Sonarr's series type is Anime"
        if any((t or "").lower() == "anime" for t in meta.get("tags") or []):
            return "tagged anime"
        genres = [(g or "").lower() for g in meta.get("genres") or []]
        if "anime" in genres:
            return "genre Anime"
        if "animation" in genres and (meta.get("original_language") or "").lower() == "japanese":
            return "Japanese animation"
        return ""

    def is_anime(self, item):
        return bool(self.anime_reason(item))

    def check_plan(self, ch, anime):
        """Which audio tracks to check against, in order, and how.

        Normal: the subtitle's own language first (words compared), then the main track (timing).
        Anime: timing only, against the original (usually Japanese) track; a dub only as a fallback, or when it's
        the only track, with more slack (dub lines are written to fit the original mouth movements, so translated
        subtitles land close to them, but not exactly). Signs, songs and notes are left out of the timing."""
        if not anime:
            return [(a, {}) for a in ch["audio"]]
        tracks, target = ch["info"]["audio"], ch["target"]
        orig = sorted([a for a in tracks if a["lang"] and a["lang"] != target],
                      key=lambda a: (a["lang"] != "jpn", not a["default"]))
        dub = [a for a in tracks if a["lang"] == target] or [a for a in tracks if not a["lang"]]
        plan = []
        if orig:
            plan.append((orig[0], {"timing_only": True, "strict": True}))
        if dub:
            slack = max(float(settings.get("anime_dub_tolerance") or 0.75), cfg().tolerance)
            plan.append((dub[0], {"timing_only": True, "strict": True, "tolerance": slack}))
        return plan or [(ch["audio"][0], {"timing_only": True, "strict": True})]

    # ------------------------------------------------------------- the check
    def job_check(self, app, file_id, manual=False, forced=False):
        f = db.q1("SELECT * FROM files WHERE app=? AND file_id=?", (app, file_id))
        if not f:
            return
        item = db.q1("SELECT * FROM items WHERE app=? AND item_id=?", (app, f["item_id"])) or {}
        if not item.get("enabled") and not (manual or forced):
            return  # unmonitored since it was queued
        # unmonitored: check and report only (Check All / Check button); Fix and Generate still act
        dub = self.dub_info(app, f)
        if dub.get("status") == "replacing":
            self._set(app, file_id, status="unchecked", detail="Dubbarr is replacing this file; the new one is "
                                                              "checked when it arrives.")
            return self.refresh_item(app, f["item_id"])
        care = settings.get("dubbarr_nodub") and (dub.get("nodub") or file_id in self.nodub.get(app, set()))
        report = not item.get("enabled") and not manual and not care
        name = f"{item.get('title', '?')} {f['label'] if app == 'sonarr' else ''}".strip()
        local = settings.map_path(f["path"])
        sig = local_sig(local)
        if sig is None:
            self._set(app, file_id, status="error", detail=self._missing_file_msg(f["path"]))
            return self.refresh_item(app, f["item_id"])
        ch, err = self.choose(local, dub)
        if err:
            self._set(app, file_id, status="error", detail=err, sig=sig, last_check=now())
            return self.refresh_item(app, f["item_id"])
        src, target = ch["source"], ch["target"]
        lname = languages.name(target)
        if not src:
            self._set(app, file_id, status="missing", detail=f"No {lname} subtitle.", source=None, verdict=None,
                      sig=sig, last_check=now())
            if settings.get("auto_generate_missing") and not report and not manual:
                self.replace(app, file_id, name, f"no {lname} subtitle", manual, missing=True,
                             anime=self.is_anime(item))
            return self.refresh_item(app, f["item_id"])
        if src["kind"] == "image":
            self.check_picture(app, f, name, local, sig, src, ch, manual, report, anime=self.is_anime(item))
            return self.refresh_item(app, f["item_id"])
        try:
            sub = self.load_sub(local, src)
        except Exception as e:  # noqa: BLE001
            self._set(app, file_id, status="error", detail=f"Couldn't read the subtitle: {e}", sig=sig, last_check=now())
            return self.refresh_item(app, f["item_id"])
        duration = ch["info"]["duration"]
        self.learn_names(app, file_id, sub, src)
        v, track = self.run_check(local, sub, src, ch, duration, anime=self.is_anime(item))
        src["audio_n"], src["audio_lang"], src["check_kw"] = track["n"], track["lang"], track["kw"]
        self.apply_verdict(app, f, item, name, local, sig, src, sub, v, duration, manual, report=report)
        if not report and src.get("kind") == "sidecar":
            self.clean_codes(app, file_id)

    def check_picture(self, app, f, name, local, sig, src, ch, manual, report=False, anime=False):
        """Picture subtitles (Blu-ray PGS, DVD VobSub): no words to read, but each picture's on-screen time is
        known, so the timing check (speech vs. subtitle on screen) still works. Usually disc subs are right."""
        file_id = f["file_id"]
        kind = "Blu-ray (PGS)" if "pgs" in src["codec"] else "DVD (VobSub)" if "dvd" in src["codec"] else src["codec"]
        store = {"source": json.dumps(src), "sig": sig, "last_check": now()}
        trust = settings.get("trust_disc_subs")
        unsure = "trusted" if trust else "image_only"
        trusted_msg = (f"Picture subtitles from the disc ({kind}). These come with the video and are almost always "
                       "in sync, so they count as good.")
        timings = media.picture_timings(local, src["n"])
        if len(timings) < 10:
            self._set(app, file_id, status=unsure, verdict=None, **store,
                      detail=trusted_msg + " There were too few lines to check the timing." if trust else
                      f"Picture subtitles ({kind}) with too few lines to check.")
            return
        sub = subs.Subtitle("srt", [subs.Cue(s, e, "picture subtitle") for s, e in timings])
        audio = ch["audio"][-1]  # the main track: disc subtitles are timed to the original audio
        v = sync.check(self.clip_fn(local, audio["n"]), sub, src["lang"], audio["lang"], ch["info"]["duration"],
                       cfg(), timing_only=True)
        src.update(audio_n=audio["n"], audio_lang=audio["lang"])
        store.update(verdict=json.dumps(v), source=json.dumps(src))
        if v["kind"] == "in_sync":
            self._set(app, file_id, status="in_sync", detail=f"Picture subtitles ({kind}): {v['detail']}", **store)
        elif v["kind"] in sync.FIXABLE:
            msg = (f"Picture subtitles ({kind}) are out of sync: {v['detail']} They're images, so Subarr can't "
                   "re-time them; Generate makes a text subtitle instead.")
            auto = self.will_replace(anime) and not settings.get("dry_run") and not report
            self._set(app, file_id, status="bad", detail=msg + (" A replacement is queued." if auto else ""), **store)
            if auto:
                self.replace(app, file_id, name, "the picture subtitles are out of sync", manual, anime=anime)
        else:
            self._set(app, file_id, status=unsure, **store,
                      detail=(trusted_msg + " The quick timing check couldn't confirm it (not enough clear dialogue).")
                      if trust else f"Picture subtitles ({kind}): {v['detail']}")

    def learn_names(self, app, file_id, sub, src):
        """Names in a subtitle of your language that a person wrote (not one Subarr generated), kept per file so
        generating any episode of the show knows how its characters are spelled and capitalised."""
        if src.get("lang") != languages.primary() or src.get("kind") == "generated":
            return
        f = db.q1("SELECT status FROM files WHERE app=? AND file_id=?", (app, file_id))
        if f and f["status"] == "generated":
            return  # Subarr's own Whisper output: not a source of spellings
        try:
            names = vocab.from_subtitle(sub, limit=60)
        except Exception:  # noqa: BLE001
            return
        db.x("UPDATE files SET names=? WHERE app=? AND file_id=?", (json.dumps(names), app, file_id))

    def learn_names_backfill(self):
        """Once: learn names from subtitle files already checked (files next to the video; embedded tracks are
        learned at their next check)."""
        if settings.get("_names_v") == 1:
            return 0
        n = 0
        marks = ",".join("?" * 4)
        for f in db.q(f"SELECT app, file_id, source FROM files WHERE names IS NULL AND status IN ({marks})",
                      ("in_sync", "fixed", "replaced", "trusted")):
            src = db.jload(f["source"], {}) or {}
            path = src.get("path") if src.get("kind") == "sidecar" else None
            if not path or not os.path.isfile(path):
                continue
            try:
                self.learn_names(f["app"], f["file_id"], subs.load(path), src)
                n += 1
            except Exception:  # noqa: BLE001
                pass
            time.sleep(0.01)
        settings.set("_names_v", 1)
        return n

    def recase_generated(self):
        """Once: capitalise known names in subtitles Whisper already generated. Words and timing unchanged;
        the original can be restored."""
        if settings.get("_recase_v") == 1:
            return 0
        n = 0
        for f in db.q("SELECT * FROM files WHERE status='generated'"):
            path = (db.jload(f["source"], {}) or {}).get("written") or ""
            if not path.lower().endswith(".srt") or not os.path.isfile(path):
                continue
            try:
                n += self.recase_file(f, path)
            except Exception as e:  # noqa: BLE001
                log.warning("couldn't fix capitals in %s: %s", path, e)
        settings.set("_recase_v", 1)
        if n:
            db.log("info", f"Capitalised names in {n} generated subtitle(s)",
                   "Names the show's other subtitles spell with a capital (and \"I\") were lower case in some "
                   "subtitles Whisper wrote. Words and timing are unchanged; each original can be restored.")
        return n

    def recase_file(self, f, path):
        item = db.q1("SELECT words FROM items WHERE app=? AND item_id=?", (f["app"], f["item_id"])) or {}
        mine = vocab.parse_list(item.get("words"))
        names = vocab.case_map(mine, self.show_names(f["app"], f["item_id"]), allow_ambiguous=mine)
        sub = subs.load(path)
        changed = False
        for c in sub.cues:
            new = vocab.fix_case(c.text, names)
            if new != c.text:
                c.text, changed = new, True
        if not changed:
            return 0
        writer.save(f["app"], f["item_id"], f["file_id"], "recase", path, sub.dumps(),
                    extra={"why": "capitalised known names"})
        db.x("UPDATE files SET sig=? WHERE app=? AND file_id=?",
             (local_sig(settings.map_path(f["path"])), f["app"], f["file_id"]))
        return 1

    @staticmethod
    def show_names(app, item_id, limit=80):
        """Names found in at least two episodes' subtitles (one is enough for a short show or a movie)."""
        rows = [db.jload(r["names"], []) or [] for r in
                db.q("SELECT names FROM files WHERE app=? AND item_id=? AND names IS NOT NULL", (app, item_id))]
        counts = collections.Counter(n for names in rows for n in set(names))
        need = 2 if len(rows) >= 4 else 1
        return [n for n, c in counts.most_common() if c >= need][:limit]

    def load_sub(self, local, src):
        if src["kind"] == "sidecar":
            return subs.load(src["path"])
        data = media.extract_sub(local, src["n"], src["fmt"])
        if data is None:
            raise RuntimeError("ffmpeg couldn't extract the embedded track")
        return subs.parse(subs.decode(data), src["fmt"])

    def clip_fn(self, local, audio_n):
        def clip(start, length):
            self.checkpoint()
            return media.audio(local, audio_n, start, length)
        return clip

    def run_check(self, local, sub, src, ch, duration, anime=False):
        """Check against the same-language audio first; if that can't decide, try the main audio track.
        Anime: see check_plan. The returned track carries how it was checked ("kw"), so a fix is verified the
        same way."""
        c = cfg()
        results = []
        for a, kw in self.check_plan(ch, anime):
            v = sync.check(self.clip_fn(local, a["n"]), sub, src["lang"], a["lang"], duration, c, **kw)
            if anime:
                lname = languages.name(a["lang"]) if a["lang"] else "main"
                v["detail"] += (f" (Anime: timing checked against the {lname} audio"
                                + (f", a dub, so within {kw['tolerance']:.2f}s counts as in sync" if kw.get("tolerance")
                                   else "") + ".)")
            t = {**a, "kw": kw}
            results.append((v, t))
            if v["kind"] in ("in_sync",) + sync.FIXABLE:
                return v, t
        if len(results) > 1:
            (v1, _), (v2, a2) = results[0], results[1]
            # a dub's script rarely matches the subtitles word for word: don't call it wrong on that alone.
            # The words being only partly alike ("unclear") is just as much a dub's doing as not at all.
            if v1["kind"] in ("mismatch", "unclear") and v2["kind"] != "mismatch":
                return v2, a2
        return results[0]

    def apply_verdict(self, app, f, item, name, local, sig, src, sub, v, duration, manual, force_fix=False,
                      report=False):
        file_id = f["file_id"]
        kind = v["kind"]
        dry = settings.get("dry_run") or report
        store = {"verdict": json.dumps(v), "source": json.dumps(src), "sig": sig, "last_check": now()}
        where = "subtitle next to the video" if src["kind"] == "sidecar" else "embedded subtitle"
        if kind == "in_sync":
            self._set(app, file_id, status="in_sync", detail=f"{v['detail']} ({where})", **store)
        elif kind in sync.FIXABLE:
            if dry or not (settings.get("auto_fix") or manual or force_fix):
                why = ("Not monitored, so nothing was changed: press Fix to re-time it." if report else
                       "Dry run: would re-time it." if dry else "Re-time it with the Fix button.")
                self._set(app, file_id, status="out_of_sync", detail=f"{v['detail']} {why}", **store)
            else:
                self._set(app, file_id, **store)
                self.fix(app, f, item, name, local, src, sub, v, duration, manual)
        elif kind in ("mismatch", "unclear"):
            anime = self.is_anime(item)
            auto = self.will_replace(anime)
            msg = v["detail"] + (" Not monitored, so nothing was changed: press Generate to replace it." if report else
                                 " Dry run: would replace it." if dry else
                                 " A replacement is queued." if auto and not manual else
                                 " Use Generate to make a new one.")
            self._set(app, file_id, status="bad", detail=msg, **store)
            if auto and not manual and not dry:
                self.replace(app, file_id, name, "the subtitle can't be fixed", manual, anime=anime)
        else:
            self._set(app, file_id, status="review", detail=v["detail"], **store)
            if not report:  # a library-wide Check All shouldn't flood Activity and notifications
                db.log("review", f"Needs review: {name}", v["detail"], app, f["item_id"], file_id)
                notify.send("review", f"Needs review: {name}", v["detail"])
        self.refresh_item(app, f["item_id"])

    # ------------------------------------------------------------- fixing
    def fix(self, app, f, item, name, local, src, sub, v, duration, manual):
        file_id = f["file_id"]
        new = sync.apply_fix(sub, v)
        fine, fine_note = self.fine_tune(local, src["audio_n"], new)
        vv = None
        if fine is not None:   # check the fine-tuned version; if it somehow doesn't confirm, the plain re-time
            vv = sync.verify(self.clip_fn(local, src["audio_n"]), fine, src["lang"], src.get("audio_lang"), duration,
                             cfg(), **(src.get("check_kw") or {}))
            if vv["kind"] == "in_sync":
                new = fine
            else:
                vv, fine_note = None, ""
        if vv is None:
            vv = sync.verify(self.clip_fn(local, src["audio_n"]), new, src["lang"], src.get("audio_lang"), duration,
                             cfg(), **(src.get("check_kw") or {}))
        if vv["kind"] != "in_sync":
            msg = f"{v['detail']} Re-timing didn't check out ({vv['detail']})"
            anime = self.is_anime(item)
            if self.will_replace(anime) and not manual:
                self._set(app, file_id, status="bad", detail=msg + " A replacement is queued.")
                self.replace(app, file_id, name, "re-timing failed", manual, anime=anime)
            else:
                self._set(app, file_id, status="bad", detail=msg + " Use Generate to make a new one.")
            db.log("failed", f"Couldn't re-time {name}", msg, app, f["item_id"], file_id)
            notify.send("failed", f"Couldn't re-time {name}", msg)
            return
        if src["kind"] == "sidecar":
            path, replace = src["path"], []
        else:
            path = writer.target_path(local, src["lang"], src["fmt"])
            replace = []
        if not writer.writable(path):
            self._set(app, file_id, status="out_of_sync",
                      detail=f"{v['detail']} Subarr can't write next to the video (media mounted read-only?).")
            return
        cid = writer.save(app, f["item_id"], file_id, "retime", path, new.dumps(), replace,
                          {"verdict": v["kind"], "detail": v["detail"]})
        extra = self.strip_if_bad(app, f, local, src, bad=True)
        msg = f"{v['detail']} Re-timed and confirmed: {vv['detail']}{fine_note}{extra}"
        self._set(app, file_id, status="fixed", detail=msg, sig=local_sig(local),
                  source=json.dumps({**src, "written": path, "change": cid}))
        db.log("fixed", f"Re-timed {name}", msg, app, f["item_id"], file_id)
        notify.send("fixed", f"Re-timed {name}", msg)
        self.media_changed(app, f)

    def speech(self, local, audio_n, samples=None):
        """Where someone is talking in the whole file: [(start, end)] seconds."""
        self.checkpoint()
        if samples is not None:
            return asr.backend.vad_long(samples)
        with media.AudioFile(local, audio_n) as af:
            self.checkpoint()
            return asr.backend.vad_long(af.samples)

    def fine_tune(self, local, audio_n, sub, samples=None):
        """Line-by-line timing (see refine.py). (new subtitle or None, note for the detail text)."""
        if not settings.get("refine_lines"):
            return None, ""
        try:
            new, st = refine.refine(sub, self.speech(local, audio_n, samples))
        except Cancelled:
            raise
        except Exception as e:  # noqa: BLE001 - only an extra polish
            log.warning("fine-tuning failed: %s", e)
            return None, ""
        if new is None:
            return None, ""
        return new, f" Fine-tuned {st['moved']} of {st['lines']} lines onto the speech (typical move {st['median_shift']:.2f}s)."

    # ------------------------------------------------------------- replacing: Bazarr first, then Whisper
    @staticmethod
    def bazarr_on():
        return bazarr.Bazarr().configured and bool(settings.get("bazarr_replace"))

    @staticmethod
    def auto_generates(anime=False):
        """Whisper may generate on its own. Not for anime unless allowed: a translation made by Whisper from
        Japanese is rough, so for anime only Bazarr is asked automatically and Generate is up to you."""
        return not anime or bool(settings.get("anime_auto_generate"))

    def will_replace(self, anime=False):
        return (bool(settings.get("auto_generate_bad")) and self.auto_generates(anime)) or self.bazarr_on()

    def replace(self, app, file_id, name, why, manual=False, missing=False, model=None, anime=None):
        """A file needs a new subtitle: ask Bazarr for a better one if it's set up, otherwise generate."""
        if settings.get("dry_run") and not manual:
            return
        if anime is None:
            f = db.q1("SELECT item_id FROM files WHERE app=? AND file_id=?", (app, file_id)) or {}
            anime = self.is_anime(db.q1("SELECT * FROM items WHERE app=? AND item_id=?", (app, f.get("item_id"))))
        gen_after = bool(manual or (settings.get("auto_generate_missing" if missing else "auto_generate_bad")
                                    and self.auto_generates(anime)))
        if self.bazarr_on():
            self._set(app, file_id, status="bazarr_queued", detail=f"Asking Bazarr for a better subtitle ({why}).")
            if manual:
                self.enqueue("bazarr_now", app, file_id, gen_after, model)
            else:
                self.enqueue("bazarr", app, file_id, gen_after)
        elif gen_after:
            self.queue_generation(app, file_id, name, why, manual, model)

    @staticmethod
    def bazarr_downloads_today():
        midnight = datetime.now().replace(hour=0, minute=0, second=0, microsecond=0).timestamp()
        return (db.q1("SELECT COUNT(*) n FROM bazarr_tried WHERE ts>=?", (midnight,)) or {}).get("n", 0)

    def job_bazarr_now(self, app, file_id, gen_after, model=None):
        self.job_bazarr(app, file_id, gen_after, manual=True, model=model)

    def job_bazarr(self, app, file_id, gen_after, manual=False, model=None):
        """Try Bazarr's other subtitles for this file, checking each one, until one is in sync (or fixable).

        A bad subtitle Bazarr downloaded is blacklisted in Bazarr: Bazarr deletes it, never picks it again, and
        searches for another one on its own, which is checked next. Otherwise Subarr asks for Bazarr's list of
        candidates and downloads the best-scoring one it hasn't tried. The first bad subtitle is kept for Restore."""
        f = db.q1("SELECT * FROM files WHERE app=? AND file_id=?", (app, file_id))
        if not f or f["status"] not in ("bazarr_queued", "bazarr_wait"):
            return
        item = db.q1("SELECT * FROM items WHERE app=? AND item_id=?", (app, f["item_id"])) or {}
        name = f"{item.get('title', '?')} {f['label'] if app == 'sonarr' else ''}".strip()
        if not item.get("enabled") and not manual:
            self._set(app, file_id, status="bad", detail="Not monitored any more: Bazarr wasn't asked.")
            return self.refresh_item(app, f["item_id"])
        b = bazarr.Bazarr()
        ep_ids = db.jload(f.get("ep_ids"), []) or []
        if app == "sonarr" and not ep_ids:
            ep_ids = self.lookup_ep_ids(app, f)
        media_id = (ep_ids[0] if ep_ids else None) if app == "sonarr" else f["item_id"]
        local = settings.map_path(f["path"])
        target = languages.primary()
        code2 = languages.file_code(target)
        max_tries = int(settings.get("bazarr_candidates") or 3)
        cap = int(settings.get("bazarr_daily_limit") or 20)
        tried = {r["key"] for r in db.q("SELECT key FROM bazarr_tried WHERE app=? AND file_id=?", (app, file_id))}
        notes, original, current, attempts = [], None, None, 0

        def mine():
            return {s["path"]: os.path.getmtime(s["path"]) for s in media.sidecars(local)
                    if s["lang"] == target and not s["forced"] and os.path.isfile(s["path"])}

        def changed(before):
            return [p for p, m in mine().items() if before.get(p) != m]

        def log_try(key, what):
            db.x("INSERT INTO bazarr_tried (ts, app, file_id, key, what) VALUES (?,?,?,?,?)",
                 (now(), app, file_id, key, what))

        def give_up(reason):
            # leave things as they were (the original bad subtitle back in place), then generate if allowed
            if current and os.path.isfile(current) and (not original or current != original[0]):
                os.remove(current)
            if original and os.path.isfile(original[1]):
                os.replace(original[1], original[0])
            msg = f"Bazarr had nothing better ({reason})." + (f" Tried: {'; '.join(notes)}." if notes else "")
            db.log("info", f"Bazarr: nothing in sync for {name}", msg, app, f["item_id"], file_id)
            if gen_after:
                self._set(app, file_id, status="bad", detail=msg + " Generating one instead.")
                self.queue_generation(app, file_id, name, "Bazarr had no subtitle in sync", manual, model)
            else:
                self._set(app, file_id, status="bad", detail=msg + " Use Generate to make one with Whisper.")
            self.refresh_item(app, f["item_id"])

        if media_id is None:
            return give_up("Sonarr doesn't list an episode for this file")
        ch, err = self.choose(local, self.dub_info(app, f))
        if err:
            return give_up(err)
        anime = self.is_anime(item)
        src = ch["source"]
        if src and src["kind"] == "sidecar":
            current = src["path"]
        duration = ch["info"]["duration"]
        try:
            if settings.get("bazarr_set_profile"):
                did = b.ensure_profile(app, f["item_id"], code2, target, settings.get("bazarr_profile") or "")
                if did:
                    notes.append(did)
                    db.log("info", f"Bazarr: set up {item.get('title', '?')}", did[0].upper() + did[1:] + ", so Bazarr "
                           "can search it now and keeps looking after it.", app, f["item_id"])
            while attempts < max_tries:
                if self.bazarr_downloads_today() >= cap:
                    if original and os.path.isfile(original[1]) and not os.path.isfile(original[0]):
                        os.replace(original[1], original[0])
                    self._set(app, file_id, status="bazarr_wait",
                              detail=f"Bazarr's daily limit ({cap} download{'s' if cap != 1 else ''}) is used up. Subarr tries again tomorrow.")
                    return self.refresh_item(app, f["item_id"])
                new = []
                if current:
                    if original is None:
                        original = [current, writer.keep_copy(current)]
                    hist = b.downloaded_by_bazarr(app, media_id, current)
                    before = mine()
                    before.pop(current, None)
                    if hist:
                        log_try(f"{hist['provider']}:{hist['subs_id']}", "blacklist")
                        b.blacklist(app, f["item_id"], media_id, hist)  # Bazarr deletes it and searches again
                        notes.append(f"blacklisted the {hist['provider']} subtitle")
                        attempts += 1
                    elif os.path.isfile(current):
                        os.remove(current)  # not Bazarr's; a copy is kept for Restore
                    current = None
                    new = changed(before)
                if not new:
                    try:
                        found = b.candidates(app, media_id)
                    except bazarr.BazarrError as e:
                        if (e.status or 0) < 500:
                            raise
                        raise bazarr.BazarrError(b.explain_search_error(app, f["item_id"], e), e.status) from None
                    cands = [c for c in found
                             if (c.get("language") or "").split(":")[0] == code2 and c.get("forced") != "True"
                             and f"{c.get('provider')}:{c.get('url') or c.get('release_info')}" not in tried]
                    if not cands:
                        return give_up("no more candidates" if notes else "Bazarr found no other subtitles")
                    c = cands[0]
                    key = f"{c.get('provider')}:{c.get('url') or c.get('release_info')}"
                    tried.add(key)
                    log_try(key, "download")
                    before = mine()
                    b.download(app, f["item_id"], media_id, c)
                    attempts += 1
                    new = changed(before)
                    if not new:
                        notes.append(f"{c.get('provider')} download didn't arrive")
                        continue
                    picked = f"{c.get('provider')} (score {c.get('score')}%)"
                else:
                    picked = "Bazarr's own pick"
                path = max(new, key=os.path.getmtime)
                sub = subs.load(path)
                cand_src = {"kind": "sidecar", "path": path, "fmt": "ass" if path.lower().endswith((".ass", ".ssa"))
                            else "srt", "lang": target}
                v, track = self.run_check(local, sub, cand_src, ch, duration, anime=anime)
                result = None
                if v["kind"] == "in_sync":
                    result = f"{picked}: {v['detail']}"
                elif v["kind"] in sync.FIXABLE:
                    fixed = sync.apply_fix(sub, v)
                    vv = sync.verify(self.clip_fn(local, track["n"]), fixed, target, track["lang"], duration, cfg(),
                                     **track["kw"])
                    if vv["kind"] == "in_sync":
                        writer.write_text(path, fixed.dumps())
                        result = f"{picked}: {v['detail']} Re-timed and confirmed."
                if result:
                    moved = [original] if original else []
                    cid = writer.record(app, f["item_id"], file_id, "bazarr", path, moved, {"picked": picked})
                    msg = f"Replaced via Bazarr. {result}" + (f" (Before that: {'; '.join(notes)}.)" if notes else "")
                    msg += self.strip_if_bad(app, f, local, src)
                    self._set(app, file_id, status="replaced", detail=msg, sig=local_sig(local), last_check=now(),
                              verdict=json.dumps(v),
                              source=json.dumps({**cand_src, "written": path, "change": cid, "check_kw": track["kw"],
                                                 "audio_n": track["n"], "audio_lang": track["lang"]}))
                    db.log("fixed", f"Replaced via Bazarr: {name}", msg, app, f["item_id"], file_id)
                    notify.send("fixed", f"Replaced via Bazarr: {name}", msg)
                    self.media_changed(app, f)
                    return self.refresh_item(app, f["item_id"])
                notes.append(f"{picked} wasn't in sync ({v['kind'].replace('_', ' ')})")
                current = path
            return give_up(f"tried {attempts}")
        except bazarr.BazarrError as e:
            return give_up(str(e))

    def strip_if_bad(self, app, f, local, src, bad=None):
        """With "Remove out-of-sync embedded tracks" on, remux out the embedded track (text or picture) that
        Subarr found to be bad. Never a track that checked out fine or couldn't be judged."""
        on = settings.get("remove_bad_embedded") or settings.get("subs_only_mine")
        if not on or not src or src.get("kind") not in ("embedded", "image"):
            return ""
        if bad is None:
            kind = (db.jload(f.get("verdict"), {}) or {}).get("kind")
            bad = kind in ("mismatch", "unclear") + sync.FIXABLE
        if not bad:
            return ""
        try:
            writer.remove_embedded(app, f["item_id"], f["file_id"], local, src["n"])
            return " The bad embedded track was removed from the video (no re-encode; original kept)."
        except Exception as e:  # noqa: BLE001
            return f" (The embedded track was kept: {e}.)"

    # ------------------------------------------------------------- subtitle clean-up
    TIDY_STATES = OK_STATES + ("out_of_sync", "bad", "missing", "review", "image_only")

    @staticmethod
    def keep_langs():
        keep = {languages.primary()}
        for w in re.split(r"[,;\s]+", settings.get("subs_also_keep") or ""):
            if w and languages.known(w.lower()):
                keep.add(languages.canonical(w.lower()))
        return keep

    def queue_tidy(self, app, item_id):
        """Monitored files whose subtitles haven't been tidied since they last changed."""
        if not settings.get("subs_only_mine") or settings.get("dry_run"):
            return
        item = db.q1("SELECT enabled FROM items WHERE app=? AND item_id=?", (app, item_id))
        if not item or not item["enabled"]:
            return
        marks = ",".join("?" * len(self.TIDY_STATES))
        for f in db.q(f"SELECT file_id, sig, tidy_sig, tidy_ts FROM files WHERE app=? AND item_id=? "
                      f"AND status IN ({marks}) AND sig IS NOT NULL", (app, item_id, *self.TIDY_STATES)):
            t = f["tidy_sig"] or ""
            if t == f["sig"] or (t == "dubbarr:" + f["sig"] and time.time() - (f["tidy_ts"] or 0) < 86400):
                continue  # done, or Dubbarr took it on in the last day
            self.enqueue("tidy", app, f["file_id"])

    @staticmethod
    def good_subtitle(f):
        """(embedded track number, file path) of the subtitle that checked out: one of them is set.
        A re-timed, Bazarr or generated subtitle is the file Subarr wrote ("written"), never the track it came
        from (that one was the bad one)."""
        src = db.jload(f.get("source"), {}) or {}
        if src.get("written"):
            return None, os.path.realpath(src["written"])
        if src.get("kind") == "sidecar" and src.get("path"):
            return None, os.path.realpath(src["path"])
        if src.get("kind") in ("embedded", "image") and src.get("n") is not None:
            return src["n"], None
        return None, None

    def tidy_plan(self, f, local, everything=False):
        """What to remove so only your language's subtitles stay (plus "also keep" languages):
        one regular, one SDH, one forced. Returns (embedded [(track, why)], sidecars [(file, why)]).

        * Other languages: embedded tracks and files next to the video. Untagged embedded tracks are kept;
          an untagged file counts as your language when that setting is on.
        * Your language: once Subarr has a subtitle that checked out, every other regular one (embedded or a
          file) is a duplicate, or the bad one it replaced, and goes. Without one that checked out, they all
          stay: there's no telling which works. SDH and forced: one each (a file first, else the checked or
          default track).
        * everything (the "Remove other subtitles" button): keep only the subtitle that checked out."""
        info = media.probe(local)
        if not info:
            return [], []
        keep, target = self.keep_langs(), languages.primary()
        good = f["status"] in OK_STATES
        checked_n, checked_path = self.good_subtitle(f) if good else (None, None)
        assume = settings.get("assume_untagged_sidecar")
        entries = [("emb", s, s["lang"]) for s in info["subs"]]
        entries += [("side", sc, sc["lang"] or (target if assume else "")) for sc in media.sidecars(local)]

        def label(lang, x):
            return ((languages.name(lang) if lang else "untagged") + (" forced" if x.get("forced") else "")
                    + (" SDH" if x.get("sdh") else ""))

        def why(kind, x, lang, extra=""):
            return (f"{extra}{label(lang, x)} subtitles" if kind == "emb"
                    else f"{extra}{label(lang, x)} subtitle file ({os.path.basename(x['path'])})")

        def is_checked(kind, x):
            return (x["n"] == checked_n) if kind == "emb" else (os.path.realpath(x["path"]) == checked_path)

        drop = []
        if everything:
            if good and (checked_n is not None or checked_path):
                # your language's SDH and forced subtitles stay (one of each): they do a different job
                spare = {}
                if settings.get("keep_sdh_forced"):
                    for role in ("sdh", "forced"):
                        xs = [(k, x) for k, x, lang in entries if lang == target and not is_checked(k, x)
                              and (x.get("forced") if role == "forced" else (x.get("sdh") and not x.get("forced")))]
                        if xs:
                            spare[role] = sorted(xs, key=lambda e: (e[0] != "side", not e[1].get("default"),
                                                                     not e[1].get("text"), e[1].get("n", 0),
                                                                     e[1].get("path", "")))[0]
                keepers = list(spare.values())
                drop = [(k, x, why(k, x, lang)) for k, x, lang in entries
                        if not is_checked(k, x) and (k, x) not in keepers]
        else:
            mine = {}
            for k, x, lang in entries:
                if lang and lang not in keep:
                    drop.append((k, x, why(k, x, lang)))
                elif lang == target:
                    role = "forced" if x.get("forced") else "sdh" if x.get("sdh") else "regular"
                    mine.setdefault(role, []).append((k, x))
            good_role = next((r for r, xs in mine.items() for k, x in xs if is_checked(k, x)), None)
            for role, xs in mine.items():
                checked = [(k, x) for k, x in xs if is_checked(k, x)]
                if role == "regular" and good_role != "regular":
                    continue  # no regular subtitle that checked out: leave them all
                if checked:
                    keepers = checked
                elif len(xs) > 1:
                    keepers = [sorted(xs, key=lambda e: (e[0] != "side", not e[1].get("default"),
                                                         not e[1].get("text"), e[1].get("n", 0), e[1].get("path", "")))[0]]
                else:
                    continue
                drop += [(k, x, why(k, x, target, "extra ")) for k, x in xs if (k, x) not in keepers]
        return ([(x, w) for k, x, w in drop if k == "emb"], [(x, w) for k, x, w in drop if k == "side"])

    def job_tidy_now(self, app, file_id):
        """The "Remove other subtitles" button: keep only the subtitle that checked out."""
        return self.job_tidy(app, file_id, everything=True)

    def job_tidy(self, app, file_id, everything=False):
        f = db.q1("SELECT * FROM files WHERE app=? AND file_id=?", (app, file_id))
        if not f or settings.get("dry_run") or f["status"] not in (OK_STATES if everything else self.TIDY_STATES):
            return
        item = db.q1("SELECT * FROM items WHERE app=? AND item_id=?", (app, f["item_id"])) or {}
        if not everything and (not settings.get("subs_only_mine") or not item.get("enabled")):
            return
        local = settings.map_path(f["path"])
        sig = local_sig(local)
        if not sig:
            return
        name = f"{item.get('title', '?')} {f['label'] if app == 'sonarr' else ''}".strip()
        emb, side = self.tidy_plan(f, local, everything)
        done, notes, handed = [], [], False
        for sc, why in side:
            try:
                writer.remove_sidecar(app, f["item_id"], file_id, sc["path"], why)
                done.append(f"moved {why} to the backup folder")
            except OSError as e:
                notes.append(f"kept {os.path.basename(sc['path'])}: {e}")
        if emb:
            whys = ", ".join(w for _, w in emb)
            tracks = [{"n": s["n"], "codec": s["codec"], "lang": s["lang"], "title": s["title"], "why": w}
                      for s, w in emb]
            if peer.request_strip(app, file_id, f["path"], tracks):
                handed = True
                done.append(f"asked Dubbarr to remove {whys} in its next remux")
            else:
                try:
                    writer.remove_embedded(app, f["item_id"], file_id, local, [s["n"] for s, _ in emb])
                    done.append(f"removed {whys} from the video (no re-encode; original kept)")
                except Exception as e:  # noqa: BLE001
                    notes.append(f"kept {whys}: {e}")
        new_sig = local_sig(local)
        upd = {"tidy_sig": ("dubbarr:" + sig) if handed else new_sig, "tidy_ts": time.time()}
        if new_sig != sig and f["sig"] == sig:
            # Subarr's own remux: the subtitle verdict still stands; renumber the checked track
            upd["sig"] = new_sig
            src = db.jload(f.get("source"), {}) or {}
            if src.get("kind") in ("embedded", "image") and src.get("n") is not None and not src.get("written"):
                src["n"] -= sum(1 for s, _ in emb if s["n"] < src["n"])
                upd["source"] = json.dumps(src)
        db.x("UPDATE files SET " + ", ".join(f"{k}=?" for k in upd) + " WHERE app=? AND file_id=?",
             (*upd.values(), app, file_id))
        self.count_extras(app, file_id)
        if everything and not (done or notes):
            done.append("there were no other subtitles")
        if done or notes:
            db.log("info" if not notes else "error", f"Tidied subtitles: {name}", "; ".join(done + notes).capitalize() + ".",
                   app, f["item_id"], file_id)
        if done and not handed:
            self.media_changed(app, f)

    # ------------------------------------------------------------- generating
    def queue_generation(self, app, file_id, name, why, manual=False, model=None):
        if settings.get("dry_run") and not manual:
            return
        self._set(app, file_id, status="gen_queued")
        if manual:
            self.enqueue("generate_now", app, file_id, model, False)
        else:
            self.enqueue("generate", app, file_id)
        db.log("info", f"Queued a new subtitle for {name}", f"Because {why}.", app,
               (db.q1("SELECT item_id FROM files WHERE app=? AND file_id=?", (app, file_id)) or {}).get("item_id"),
               file_id)

    @staticmethod
    def lookup_ep_ids(app, f):
        """Ask Sonarr which episode(s) a file is (rows from before Subarr kept episode IDs, or a missed sync)."""
        try:
            ids = sorted(e["id"] for e in arr.client(app).episodes(f["item_id"])
                         if e.get("episodeFileId") == f["file_id"] and e.get("id"))
        except Exception as e:  # noqa: BLE001
            log.warning("Couldn't look up episode IDs for file %s: %s", f["file_id"], e)
            return []
        if ids:
            db.x("UPDATE files SET ep_ids=? WHERE app=? AND file_id=?", (json.dumps(ids), app, f["file_id"]))
        return ids

    def job_generate_now(self, app, file_id, model=None, regen=False):
        self.job_generate(app, file_id, manual=True, model=model, regen=regen)

    def original_subtitle(self, local, orig, target):
        """The subtitle that was there before Subarr changed anything (for names and its own lines)."""
        if not orig:
            return None
        try:
            if orig.get("kind") == "sidecar" and orig.get("backup") and os.path.isfile(orig["backup"]):
                with open(orig["backup"], "rb") as fh:
                    return subs.parse(subs.decode(fh.read()), subs.fmt_of(orig.get("path") or orig["backup"]))
            if orig.get("kind") == "embedded":
                info = media.probe(local) or {"subs": []}
                s = info["subs"][orig["n"]] if orig["n"] < len(info["subs"]) else None
                if s and s["codec"] == orig.get("codec") and s["lang"] == target:  # still the same track
                    return self.load_sub(local, orig)
        except Exception:  # noqa: BLE001
            return None
        return None

    def job_generate(self, app, file_id, manual=False, model=None, regen=False):
        f = db.q1("SELECT * FROM files WHERE app=? AND file_id=?", (app, file_id))
        if not f or f["status"] != "gen_queued":
            return
        it = db.q1("SELECT enabled FROM items WHERE app=? AND item_id=?", (app, f["item_id"])) or {}
        if not it.get("enabled") and not manual:
            self._set(app, file_id, status="bad" if f["verdict"] else "missing")
            return self.refresh_item(app, f["item_id"])
        item = db.q1("SELECT * FROM items WHERE app=? AND item_id=?", (app, f["item_id"])) or {}
        name = f"{item.get('title', '?')} {f['label'] if app == 'sonarr' else ''}".strip()
        local = settings.map_path(f["path"])
        ch, err = self.choose(local, self.dub_info(app, f))
        if err:
            self._set(app, file_id, status="error", detail=err)
            return self.refresh_item(app, f["item_id"])
        target = ch["target"]
        src = ch["source"]
        prev = db.jload(f.get("source"), {}) or {}
        ours = prev.get("kind") in ("generated", "realigned")
        regen = regen or ours
        audio = ch["audio"][0]
        if audio["lang"] != target and len(ch["audio"]) > 1:
            audio = ch["audio"][-1]  # the main track; translate from it
        path = writer.target_path(local, target, "srt")
        if not writer.writable(path):
            self._set(app, file_id, status="error", detail="Subarr can't write next to the video (media read-only?).")
            return self.refresh_item(app, f["item_id"])
        old, orig = None, None
        if regen:
            # the subtitle next to the video is Subarr's own earlier output: borrowing names or lines from it
            # would copy its mistakes. Go back to what was there before Subarr touched the file.
            orig = prev.get("orig")
            old = self.original_subtitle(local, orig, target)
        elif src and src["kind"] in ("sidecar", "embedded"):
            orig = dict(src)
            try:
                old = self.load_sub(local, src)
            except Exception:  # noqa: BLE001 - no old text to borrow from: fine
                old = None
        names = vocab.from_subtitle(old) if old else []
        mine = vocab.parse_list(item.get("words"))
        show = self.show_names(app, f["item_id"])
        hints = vocab.hotwords(mine, names, show,
                               [item.get("title") or ""] + [x for x in (f.get("ep_title") or "").split(" / ") if x])
        casing = vocab.case_map(mine, names, show, allow_ambiguous=mine)
        t = now()
        track = media.AudioFile(local, audio["n"])   # on disk, not in memory: see media.AudioFile
        try:
            samples = track.samples
            if samples.size < asr.SR * 10:
                self._set(app, file_id, status="error", detail="Couldn't read the audio.")
                return self.refresh_item(app, f["item_id"])
            try:
                sub, info = generate.generate(samples, audio["lang"], target, model=model, hotwords=hints, old=old,
                                              names=casing)
            except generate.GenerateError as e:
                self._set(app, file_id, status="review", detail=str(e))
                db.log("review", f"Couldn't generate {name}", str(e), app, f["item_id"], file_id)
                return self.refresh_item(app, f["item_id"])
            fine, fine_note = self.fine_tune(local, audio["n"], sub, samples)
            if fine is not None:
                sub = fine
                info["fine"] = fine_note.strip()
            del samples
        finally:
            track.close()   # the temporary audio file goes, whatever happened
        # the bad subtitle (if it was a file) is moved aside so players don't pick it
        replace = []
        if regen:
            if prev.get("written") and os.path.isfile(prev["written"]):
                replace.append(prev["written"])  # the earlier version goes to the backup: Restore steps back to it
        elif src and src["kind"] == "sidecar":
            replace.append(src["path"])
        realigned = info.get("realigned")
        if realigned and sub.fmt != "srt":
            path = writer.target_path(local, target, sub.fmt)  # keep ASS styling / VTT
        cid = writer.save(app, f["item_id"], file_id, "realign" if realigned else "generate", path, sub.dumps(),
                          replace, {"lines": info["lines"], "task": info["task"], "model": info["model"]})
        took = now() - t
        if realigned:
            msg = (f"Re-timed line by line: kept the old subtitle's own lines ({info['matched']:.0%} of the dialogue "
                   f"matched what's said) and placed each one where it's spoken ({info['model']} model, "
                   f"{took / 60:.0f} min).")
        else:
            how = "translated to English" if info["task"] == "translate" else "transcribed"
            msg = (f"Generated {info['lines']} lines ({how} with the {info['model']} model, {took / 60:.0f} min)."
                   + (f" Name hints: {hints[:120]}{'…' if len(hints) > 120 else ''}." if hints else "")
                   + (" The old subtitle was moved to the backup folder." if replace else ""))
        if info.get("fine"):
            msg += " " + info["fine"]
        if regen:
            msg = "Regenerated. " + msg.replace(" The old subtitle was moved to the backup folder.", "") + \
                " The previous version was kept (Restore original goes back to it)."
        else:
            msg += self.strip_if_bad(app, f, local, src)
            if orig and orig.get("kind") == "sidecar":
                ch_row = db.q1("SELECT extra FROM changes WHERE id=?", (cid,)) or {}
                for o, bak in (db.jload(ch_row.get("extra"), {}) or {}).get("moved") or []:
                    if o == orig.get("path"):
                        orig["backup"] = bak
        self._set(app, file_id, status="fixed" if realigned else "generated", detail=msg, sig=local_sig(local),
                  source=json.dumps({"kind": "realigned" if realigned else "generated", "written": path,
                                     "change": cid, "lang": target, "model": info["model"], "orig": orig}))
        what = "Re-timed line by line" if realigned else "Generated subtitles for"
        db.log("fixed" if realigned else "generated", f"{what} {name}", msg, app, f["item_id"], file_id)
        notify.send("fixed" if realigned else "generated", f"{what} {name}", msg)
        self.media_changed(app, f)
        self.refresh_item(app, f["item_id"])

    # ------------------------------------------------------------- buttons
    def job_survey_item(self, app, item_id):
        """Check All: list the item's files and check each once. Unmonitored: report only."""
        if not db.q1("SELECT 1 FROM items WHERE app=? AND item_id=?", (app, item_id)):
            self.sync_library(app)
        self.sync_files(app, item_id)
        it = db.q1("SELECT enabled FROM items WHERE app=? AND item_id=?", (app, item_id)) or {}
        for r in db.q("SELECT file_id, status FROM files WHERE app=? AND item_id=?", (app, item_id)):
            if r["status"] in ("ignored", "gen_queued", "bazarr_queued", "bazarr_wait"):
                continue
            self.enqueue("check" if it.get("enabled") else "check_once", app, r["file_id"])

    def job_check_once(self, app, file_id):
        self.job_check(app, file_id, forced=True)

    def job_check_now(self, app, file_id):
        self.job_check(app, file_id, manual=False, forced=True)

    def job_check_deep(self, app, file_id):
        """Check thoroughly: 18 spots across the whole runtime instead of 5, to catch one bad scene or a slow
        drift the quick check can miss. A few minutes per episode."""
        THOROUGH.on = True
        try:
            self.job_check(app, file_id, manual=False, forced=True)
        finally:
            THOROUGH.on = False

    def job_fix_now(self, app, file_id):
        """Fix button: re-check (the file may have changed) and re-time even if auto-fix is off."""
        f = db.q1("SELECT * FROM files WHERE app=? AND file_id=?", (app, file_id))
        if not f:
            return
        if settings.get("dry_run"):
            db.log("info", "Dry run is on", "Turn it off in Settings to let Subarr change files.")
            return
        self.job_check(app, file_id, manual=True)

    def job_restore(self, change_id):
        ch = writer.restore(change_id)
        db.x("UPDATE files SET status='ignored', detail=?, sig=NULL WHERE app=? AND file_id=?",
             ("Restored the original. Subarr leaves this file alone until you press Check.", ch["app"], ch["file_id"]))
        f = db.q1("SELECT * FROM files WHERE app=? AND file_id=?", (ch["app"], ch["file_id"]))
        if f:
            db.x("UPDATE files SET sig=? WHERE app=? AND file_id=?",
                 (local_sig(settings.map_path(f["path"])), ch["app"], ch["file_id"]))
            self.refresh_item(ch["app"], f["item_id"])
            self.media_changed(ch["app"], f)
        db.log("info", "Restored original subtitle", ch["path"], ch["app"], ch["item_id"], ch["file_id"])


engine = Engine()
