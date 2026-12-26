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
    "monitor_new": False,              # new shows/movies from Sonarr/Radarr start monitored
    "assume_untagged_sidecar": True,   # a sidecar with no language in its name counts as your language
    "check_forced": False,
    "trust_disc_subs": True,           # picture subtitles (PGS/VobSub) count as good unless their timing is clearly off             # forced subtitles only cover a few lines: skipped by default
    # subtitle clean-up: keep only your language (one regular, one SDH, one forced) plus "also keep" languages
    "refine_lines": True,              # after Generate and Fix, move each line onto the speech around it
    "keep_sdh_forced": True,           # "Remove other subtitles" keeps one SDH and one forced in your language
    "clean_codes": True,               # remove \h, \N, {\i1} etc. from SRT/VTT files (players show them as text)
    "subs_only_mine": True,
    "subs_also_keep": "",
    "remove_bad_embedded": False,      # remux out an embedded track that was out of sync (sidecar written instead)
    # bazarr: try a better human-made subtitle before generating
    "bazarr_url": "",
    "bazarr_api_key": "",
    "bazarr_replace": True,            # when a subtitle can't be fixed (or is missing and generation is on)
    # anime: subtitles translated from the Japanese don't match an English dub word for word
    "anime_detect": True,              # Sonarr series type Anime, an "anime" tag, or genre Anime
    "anime_auto_generate": False,      # let Whisper generate for anime on its own (otherwise only Bazarr is asked)
    "anime_dub_tolerance": 0.75,       # seconds of slack when only a dub can be checked against
    "bazarr_set_profile": True,        # Try Bazarr gives a show with no languages profile one with your language
    "bazarr_profile": "",              # which one (name or ID); empty: one that's only your language
    "bazarr_candidates": 3,            # downloads to try per file before generating
    "bazarr_daily_limit": 20,          # downloads per day, all files together (provider quotas)
    # dubbarr (the sister app): shares what each audio track really is, takes turns rewriting videos
    "dubbarr_url": "",
    "dubbarr_api_key": "",
    "dubbarr_nodub": True,             # files with no audio in your language get their subtitles looked after,
                                       # even if the show isn't monitored here
    # sync check
    "check_clips": 5,                  # good clips wanted per file
    "min_clips": 3,                    # fewer than this -> Needs review
    "clip_seconds": 30,
    "sync_tolerance": 0.35,            # seconds; under this counts as in sync
    "skip_edges_sec": 120,             # skip the first/last N seconds (openings, credits)
    # whisper
    "whisper_device": "auto",          # auto | cpu | cuda
    "check_model": "small",
    "generate_model": "auto",          # auto: large-v3-turbo with a GPU, small on a CPU
    "cpu_threads": 0,
    "whisper_idle_minutes": 5,         # stop the Whisper process after this long idle (frees the GPU/RAM)                  # 0 = let faster-whisper decide
    "quiet_hours": "",                 # e.g. "1-7": full generation only runs in these hours (empty = any time)
    "check_hours": "",                 # e.g. "1-7": automatic checks only run in these hours (empty = any time)
    "check_days": [0, 1, 2, 3, 4, 5, 6],  # weekdays automatic work may run (0 = Monday)
    "max_line_chars": 42,
    # backups
    "backup_days": 30,                 # originals Subarr replaced are kept this long (Restore button)
    "video_backup_days": 7,            # original videos (before a bad embedded track was removed): big, so shorter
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
    "monitor_optin_done": False,
    "picture_check_done": False,
    "gen_auto_done": False,
}

SECRET_KEYS = {"sonarr_api_key", "radarr_api_key", "bazarr_api_key", "dubbarr_api_key", "plex_token", "jellyfin_api_key", "secret_key", "api_key"}

ENV_OVERRIDES = {
    "sonarr_url": "SONARR_URL",
    "sonarr_api_key": "SONARR_API_KEY",
    "radarr_url": "RADARR_URL",
    "radarr_api_key": "RADARR_API_KEY",
    "bazarr_url": "BAZARR_URL",
    "dubbarr_url": "DUBBARR_URL",
    "dubbarr_api_key": "DUBBARR_API_KEY",
    "bazarr_api_key": "BAZARR_API_KEY",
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
    if not get("monitor_optin_done"):
        # v0.3: monitoring is opt-in per show. Libraries synced by earlier versions had everything on:
        # turn it all off, and forget errors from before (mostly path problems).
        db.x("UPDATE items SET enabled=0")
        db.x("UPDATE files SET status='unchecked', detail=NULL, sig=NULL WHERE status IN ('error','unchecked','review')")
        db.x("UPDATE items SET summary='{}', state='none'")
        set("monitor_optin_done", True)
    if not get("gen_auto_done"):
        if get("generate_model") == "small":
            set("generate_model", "auto")
        set("gen_auto_done", True)
    if not get("picture_check_done"):
        # v0.4: picture subtitles get a timing check and can be trusted: look at them again
        db.x("UPDATE files SET status='unchecked', sig=NULL WHERE status='image_only'")
        set("picture_check_done", True)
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


def allowed_days(dt):
    days = get("check_days")
    return not isinstance(days, list) or not days or dt.weekday() in days


def checks_allowed(dt):
    """Automatic checks may run now (schedule: days + hours)."""
    return allowed_days(dt) and _in_hours("check_hours", dt.hour)


def generation_allowed(dt):
    """Automatic full generation may run now (its own hours, on the same days)."""
    return allowed_days(dt) and _in_hours("quiet_hours", dt.hour)


def in_quiet_hours(hour):
    return _in_hours("quiet_hours", hour)


def _in_hours(key, hour):
    """True inside an "a-b" hour window (wraps past midnight). Empty = any time."""
    v = (get(key) or "").strip()
    if not v or "-" not in v:
        return True
    try:
        a, b = (int(x) % 24 for x in v.split("-", 1))
    except ValueError:
        return True
    if a == b:
        return True
    return a <= hour < b if a < b else (hour >= a or hour < b)
