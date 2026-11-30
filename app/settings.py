"""Settings stored in the database, with environment-variable overrides for secrets."""
import json
import os
import secrets

from . import db

DEFAULTS = {
    "sonarr_url": "",
    "sonarr_api_key": "",
    "radarr_url": "",
    "radarr_api_key": "",
    # security (mirrors Sonarr/Radarr)
    "auth_method": "forms",            # forms | basic | external
    "auth_required": "enabled",        # enabled | disabled_for_local
    "api_key": "",
    "secret_key": "",
    # behaviour
    "dry_run": True,                   # check and report only; nothing is written
    "scan_interval_min": 360,
    "path_mappings": "",               # lines of  /path/in/sonarr=/path/in/subarr
    "subtitle_language": "eng",        # the subtitle language you want
    "auto_fix": True,                  # re-time out-of-sync subtitles
    "auto_generate_missing": False,    # generate when there is no subtitle at all
    "auto_generate_bad": True,         # generate when a subtitle can't be fixed (wrong episode, different cut...)
    "assume_untagged_sidecar": True,   # a sidecar with no language in its name counts as your language
    "check_forced": False,             # forced subtitles only cover a few lines: skipped by default
    "remove_bad_embedded": False,      # remux out an embedded track that was out of sync (sidecar written instead)
    "output_tag": "",                  # extra name part for files Subarr writes, e.g. "subarr" -> Show.en.subarr.srt
    # sync check
    "check_clips": 5,                  # good clips wanted per file
    "min_clips": 3,                    # fewer than this -> Needs review
    "clip_seconds": 30,
    "sync_tolerance": 0.35,            # seconds; under this counts as in sync
    "skip_edges_sec": 120,             # skip the first/last N seconds (openings, credits)
    # whisper
    "whisper_device": "auto",          # auto | cpu | cuda
    "check_model": "small",
    "generate_model": "small",
    "cpu_threads": 0,                  # 0 = let faster-whisper decide
    "quiet_hours": "",                 # e.g. "01-07": full generation only runs in these hours (empty = any time)
    "max_line_chars": 42,
    # backups
    "backup_days": 30,                 # originals Subarr replaced are kept this long (Restore button)
    # notifications (Apprise URLs, one per line)
    "notify_urls": "",
    "notify_events": ["fixed", "generated", "review", "failed"],
    # plex / jellyfin (optional)
    "plex_url": "",
    "plex_token": "",
    "plex_path_mappings": "",
    "jellyfin_url": "",
    "jellyfin_api_key": "",
    "last_backup": 0,
}

SECRET_KEYS = {"sonarr_api_key", "radarr_api_key", "plex_token", "jellyfin_api_key", "secret_key", "api_key"}

ENV_OVERRIDES = {
    "sonarr_url": "SONARR_URL",
    "sonarr_api_key": "SONARR_API_KEY",
    "radarr_url": "RADARR_URL",
    "radarr_api_key": "RADARR_API_KEY",
    "plex_url": "PLEX_URL",
    "plex_token": "PLEX_TOKEN",
    "jellyfin_url": "JELLYFIN_URL",
    "jellyfin_api_key": "JELLYFIN_API_KEY",
    "whisper_device": "WHISPER_DEVICE",
    "api_key": "SUBARR_API_KEY",
}


def _secret_file(var):
    """Support Docker secrets: FOO_FILE=/run/secrets/foo."""
    path = os.environ.get(var + "_FILE")
    if path and os.path.isfile(path):
        with open(path) as f:
            return f.read().strip()
    return None


def env_value(key):
    var = ENV_OVERRIDES.get(key)
    if not var:
        return None
    return _secret_file(var) or os.environ.get(var) or None


def get(key):
    ev = env_value(key)
    if ev is not None:
        return ev
    row = db.q1("SELECT value FROM settings WHERE key=?", (key,))
    if row is None:
        return DEFAULTS.get(key)
    try:
        return json.loads(row["value"])
    except ValueError:
        return row["value"]


def set(key, value):  # noqa: A001
    db.x("INSERT INTO settings (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
         (key, json.dumps(value)))


def all_public():
    """Settings for the UI. Secrets are masked and never sent to the browser."""
    out = {}
    for k in DEFAULTS:
        v = get(k)
        out[k] = mask(v) if k in SECRET_KEYS and k != "api_key" else v
        out[k + "_from_env"] = env_value(k) is not None
    return out


def mask(v):
    if not v:
        return ""
    return "•" * 8 + str(v)[-4:]


def ensure_bootstrap():
    if not get("secret_key"):
        set("secret_key", secrets.token_urlsafe(48))
    if not get("api_key"):
        set("api_key", secrets.token_hex(16))


def path_mappings(key="path_mappings"):
    maps = []
    for line in (get(key) or "").splitlines():
        if "=" in line:
            a, b = line.split("=", 1)
            a, b = a.strip(), b.strip()
            if a and b:
                maps.append((a.rstrip("/"), b.rstrip("/")))
    return maps


def map_path(path, key="path_mappings"):
    """Translate a path as Sonarr/Radarr sees it into a path inside this container."""
    if not path:
        return None
    for src, dst in path_mappings(key):
        if path == src or path.startswith(src + "/"):
            return dst + path[len(src):]
    return path


def in_quiet_hours(hour):
    """True if full generation may run at this hour. Empty setting = any time."""
    v = (get("quiet_hours") or "").strip()
    if not v or "-" not in v:
        return True
    try:
        a, b = (int(x) % 24 for x in v.split("-", 1))
    except ValueError:
        return True
    if a == b:
        return True
    return a <= hour < b if a < b else (hour >= a or hour < b)
