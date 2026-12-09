"""SQLite storage. One connection shared across threads, guarded by a lock."""
import json
import os
import sqlite3
import threading
import time

CONFIG_DIR = os.environ.get("SUBARR_CONFIG", "/config")
DB_PATH = os.path.join(CONFIG_DIR, "subarr.db")

SCHEMA = """
CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT);
CREATE TABLE IF NOT EXISTS users (id INTEGER PRIMARY KEY, username TEXT UNIQUE, pw_hash TEXT);
CREATE TABLE IF NOT EXISTS items (
  app TEXT, item_id INTEGER, title TEXT, sort_title TEXT, year INTEGER, path TEXT,
  meta TEXT, enabled INTEGER DEFAULT 0, file_count INTEGER DEFAULT 0,
  summary TEXT DEFAULT '{}', state TEXT DEFAULT 'none', last_sync REAL,
  PRIMARY KEY (app, item_id));
CREATE TABLE IF NOT EXISTS files (
  app TEXT, file_id INTEGER, item_id INTEGER, label TEXT, season INTEGER, episode INTEGER,
  path TEXT, size INTEGER, audio TEXT, arr_subs TEXT,
  sig TEXT, status TEXT DEFAULT 'unchecked', detail TEXT, verdict TEXT, source TEXT,
  last_check REAL, updated_at REAL,
  PRIMARY KEY (app, file_id));
CREATE INDEX IF NOT EXISTS files_item ON files(app, item_id);
CREATE INDEX IF NOT EXISTS files_status ON files(status);
CREATE TABLE IF NOT EXISTS changes (
  id INTEGER PRIMARY KEY AUTOINCREMENT, ts REAL, app TEXT, item_id INTEGER, file_id INTEGER,
  kind TEXT, path TEXT, backup_path TEXT, extra TEXT, status TEXT DEFAULT 'active');
CREATE TABLE IF NOT EXISTS activity (
  id INTEGER PRIMARY KEY AUTOINCREMENT, ts REAL, app TEXT, item_id INTEGER,
  file_id INTEGER, kind TEXT, title TEXT, message TEXT);
CREATE INDEX IF NOT EXISTS activity_item ON activity(app, item_id);
CREATE TABLE IF NOT EXISTS bazarr_tried (
  id INTEGER PRIMARY KEY AUTOINCREMENT, ts REAL, app TEXT, file_id INTEGER, key TEXT, what TEXT);
CREATE INDEX IF NOT EXISTS bazarr_tried_file ON bazarr_tried(app, file_id);
"""
MIGRATIONS = ["ALTER TABLE files ADD COLUMN ep_ids TEXT", "ALTER TABLE files ADD COLUMN ep_title TEXT",
              "ALTER TABLE items ADD COLUMN words TEXT", "ALTER TABLE items ADD COLUMN anime INTEGER",
              "ALTER TABLE files ADD COLUMN tidy_sig TEXT", "ALTER TABLE files ADD COLUMN tidy_ts REAL",
              "ALTER TABLE files ADD COLUMN extras INTEGER", "ALTER TABLE files ADD COLUMN names TEXT"]

_lock = threading.RLock()
_conn = None


def conn():
    global _conn
    if _conn is None:
        os.makedirs(CONFIG_DIR, exist_ok=True)
        _conn = sqlite3.connect(DB_PATH, check_same_thread=False, timeout=30)
        _conn.row_factory = sqlite3.Row
        _conn.execute("PRAGMA journal_mode=WAL")
        _conn.executescript(SCHEMA)
        for m in MIGRATIONS:
            try:
                _conn.execute(m)
            except sqlite3.OperationalError:
                pass  # already done
        _conn.commit()
    return _conn


def q(sql, args=()):
    with _lock:
        return [dict(r) for r in conn().execute(sql, args).fetchall()]


def q1(sql, args=()):
    rows = q(sql, args)
    return rows[0] if rows else None


def x(sql, args=()):
    with _lock:
        c = conn()
        cur = c.execute(sql, args)
        c.commit()
        return cur.lastrowid


def log(kind, title, message="", app=None, item_id=None, file_id=None):
    x("INSERT INTO activity (ts, app, item_id, file_id, kind, title, message) VALUES (?,?,?,?,?,?,?)",
      (time.time(), app, item_id, file_id, kind, title, message))
    x("DELETE FROM activity WHERE id < (SELECT COALESCE(MAX(id),0) - 20000 FROM activity)")


def jload(s, default=None):
    if not s:
        return default
    try:
        return json.loads(s)
    except (ValueError, TypeError):
        return default


def backup():
    """Nightly copy of the database next to it (keeps 7)."""
    with _lock:
        dest_dir = os.path.join(CONFIG_DIR, "backups")
        os.makedirs(dest_dir, exist_ok=True)
        dest = os.path.join(dest_dir, time.strftime("subarr-%Y%m%d.db"))
        b = sqlite3.connect(dest)
        conn().backup(b)
        b.close()
        files = sorted(f for f in os.listdir(dest_dir) if f.endswith(".db"))
        for old in files[:-7]:
            os.remove(os.path.join(dest_dir, old))
