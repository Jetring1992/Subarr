"""Writing subtitles next to videos, with every replaced file kept for undo.

Originals go to a hidden `.subarr-backup` folder next to the video (a rename on the same disk, nothing copied),
and are deleted after the backup period. Restore puts them back exactly.
"""
import json
import logging
import os
import shutil
import time

from . import db, languages, media, peer, settings

log = logging.getLogger("subarr.writer")
BACKUP_DIR = ".subarr-backup"


def target_path(video, lang, ext):
    """Show.en.srt: the name Bazarr, Plex, Jellyfin and Emby all read the language from. (An extra word, as in
    Show.en.subarr.srt, makes Bazarr think the subtitle is missing and download another one.)"""
    stem = os.path.splitext(video)[0]
    return ".".join([stem, languages.file_code(lang), ext])


def writable(path):
    d = os.path.dirname(path) or "."
    return os.path.isdir(d) and os.access(d, os.W_OK)


def backup(path):
    """Move a file into the backup folder next to it. Returns the backup path."""
    folder = os.path.join(os.path.dirname(path), BACKUP_DIR)
    os.makedirs(folder, exist_ok=True)
    dest = os.path.join(folder, f"{time.strftime('%Y%m%d-%H%M%S')}.{os.path.basename(path)}")
    os.replace(path, dest)
    return dest


def keep_copy(path):
    """Copy a file into the backup folder (for when something else is about to delete it)."""
    folder = os.path.join(os.path.dirname(path), BACKUP_DIR)
    os.makedirs(folder, exist_ok=True)
    dest = os.path.join(folder, f"{time.strftime('%Y%m%d-%H%M%S')}.{os.path.basename(path)}")
    shutil.copy2(path, dest)
    return dest


def record(app, item_id, file_id, kind, path, moved, extra=None):
    """Log a change made outside save() so Restore can undo it."""
    return db.x("INSERT INTO changes (ts, app, item_id, file_id, kind, path, backup_path, extra) VALUES (?,?,?,?,?,?,?,?)",
                (time.time(), app, item_id, file_id, kind, path, None, json.dumps({**(extra or {}), "moved": moved})))


def write_text(path, text):
    tmp = path + ".subarr-tmp"
    with open(tmp, "w", encoding="utf-8", newline="\n") as f:
        f.write(text)
    os.replace(tmp, path)


def save(app, item_id, file_id, kind, path, text, replace=(), extra=None):
    """Write `text` to `path`. Files in `replace` (and an existing file at `path`) are backed up first.

    Returns the change id."""
    moved = []
    for p in dict.fromkeys(list(replace) + [path]):
        if p and os.path.isfile(p):
            moved.append([p, backup(p)])
    try:
        write_text(path, text)
    except OSError:
        for orig, bak in moved:  # put things back the way they were
            os.replace(bak, orig)
        raise
    return db.x("INSERT INTO changes (ts, app, item_id, file_id, kind, path, backup_path, extra) VALUES (?,?,?,?,?,?,?,?)",
                (time.time(), app, item_id, file_id, kind, path, None,
                 json.dumps({**(extra or {}), "moved": moved})))


def remove_embedded(app, item_id, file_id, video, sub_n):
    """Remux the video without one subtitle track, or a list of them. Original kept in the backup folder."""
    st = os.stat(video)
    if st.st_nlink > 1:
        raise RuntimeError("the file is hardlinked (probably still seeding), so it wasn't rewritten")
    with peer.file_lock(app, file_id):  # Dubbarr may want to rewrite this video too: take turns
        return _remove_embedded(app, item_id, file_id, video, sub_n)


def _remove_embedded(app, item_id, file_id, video, sub_n):
    before = media.probe(video)
    tmp = os.path.join(os.path.dirname(video), "." + os.path.basename(video) + ".subarr-tmp" +
                       os.path.splitext(video)[1])
    try:
        media.remove_sub_track(video, sub_n, tmp)
        after = media.probe(tmp)
        gone = 1 if isinstance(sub_n, int) else len(set(sub_n))
        if not after or len(after["audio"]) != len(before["audio"]) or len(after["subs"]) != len(before["subs"]) - gone \
                or abs(after["duration"] - before["duration"]) > 1.5:
            raise RuntimeError("the remuxed file didn't check out (tracks or length changed)")
        bak = backup(video)
        os.replace(tmp, video)
    finally:
        if os.path.exists(tmp):
            os.remove(tmp)
    return db.x("INSERT INTO changes (ts, app, item_id, file_id, kind, path, backup_path, extra) VALUES (?,?,?,?,?,?,?,?)",
                (time.time(), app, item_id, file_id, "remove_embedded", video, bak,
                 json.dumps({"moved": [[video, bak]], "track": sub_n})))


def remove_sidecar(app, item_id, file_id, path, why=""):
    """Move a subtitle file next to the video into the backup folder (Restore puts it back)."""
    bak = backup(path)
    return record(app, item_id, file_id, "remove_sidecar", path, [[path, bak]], {"why": why})


def restore(change_id):
    """Undo a change: remove what Subarr wrote and put the originals back."""
    ch = db.q1("SELECT * FROM changes WHERE id=?", (change_id,))
    if not ch or ch["status"] != "active":
        raise RuntimeError("nothing to restore")
    extra = db.jload(ch["extra"], {}) or {}
    moved = extra.get("moved") or []
    missing = [bak for _, bak in moved if not os.path.isfile(bak)]
    if missing:
        raise RuntimeError("the kept original is gone (backup period over?)")
    if ch["kind"] != "remove_embedded" and ch["path"] and os.path.isfile(ch["path"]):
        if ch["path"] not in [o for o, _ in moved]:
            os.remove(ch["path"])
    for orig, bak in moved:
        os.replace(bak, orig)
    db.x("UPDATE changes SET status='restored' WHERE id=?", (change_id,))
    return ch


def cleanup(days, video_days=None):
    """Delete originals older than the backup period (original videos: their own, shorter period)."""
    cutoff = time.time() - days * 86400
    vcut = time.time() - (video_days if video_days is not None else days) * 86400
    n = 0
    for ch in db.q("SELECT * FROM changes WHERE status='active' AND ((kind!='remove_embedded' AND ts<?) OR "
                   "(kind='remove_embedded' AND ts<?))", (cutoff, vcut)):
        for _, bak in (db.jload(ch["extra"], {}) or {}).get("moved") or []:
            try:
                if os.path.isfile(bak):
                    os.remove(bak)
                    n += 1
                folder = os.path.dirname(bak)
                if os.path.isdir(folder) and not os.listdir(folder):
                    shutil.rmtree(folder, ignore_errors=True)
            except OSError as e:
                log.warning("couldn't remove %s: %s", bak, e)
        db.x("UPDATE changes SET status='expired' WHERE id=?", (ch["id"],))
    return n


VIDEO_EXT = (".mkv", ".mp4", ".m4v", ".avi", ".ts", ".m2ts", ".mov", ".wmv", ".webm")


def backup_folders():
    """Every .subarr-backup folder: next to the files Subarr knows, and wherever a change put one."""
    dirs = set()
    for r in db.q("SELECT DISTINCT path FROM files"):
        dirs.add(os.path.join(os.path.dirname(settings.map_path(r["path"])), BACKUP_DIR))
    for ch in db.q("SELECT extra FROM changes WHERE status='active'"):
        for _, bak in (db.jload(ch["extra"], {}) or {}).get("moved") or []:
            dirs.add(os.path.dirname(bak))
    return sorted(d for d in dirs if os.path.isdir(d))


def backup_usage():
    """{videos: {n, bytes}, subtitles: {n, bytes}, folders}"""
    out = {"videos": {"n": 0, "bytes": 0}, "subtitles": {"n": 0, "bytes": 0}, "folders": 0}
    for d in backup_folders():
        out["folders"] += 1
        for name in os.listdir(d):
            p = os.path.join(d, name)
            try:
                size = os.path.getsize(p)
            except OSError:
                continue
            k = "videos" if name.lower().endswith(VIDEO_EXT) else "subtitles"
            out[k]["n"] += 1
            out[k]["bytes"] += size
    return out


def clear_backups(videos_only=False):
    """Delete backups now (the "Clear backups" button). Restore no longer works for what's deleted.
    Returns (files, bytes) deleted."""
    n = size = 0
    for d in backup_folders():
        for name in os.listdir(d):
            if videos_only and not name.lower().endswith(VIDEO_EXT):
                continue
            p = os.path.join(d, name)
            try:
                if os.path.isfile(p):
                    size += os.path.getsize(p)
                    os.remove(p)
                    n += 1
            except OSError as e:
                log.warning("couldn't delete %s: %s", p, e)
        try:
            if not os.listdir(d):
                os.rmdir(d)
        except OSError:
            pass
    q = "UPDATE changes SET status='expired' WHERE status='active'"
    db.x(q + (" AND kind='remove_embedded'" if videos_only else ""))
    return n, size
