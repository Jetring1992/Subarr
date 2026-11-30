"""Optional: tell Plex and/or Jellyfin about a subtitle Subarr wrote, so it shows up right away."""
import logging
import os

import httpx

from . import settings

log = logging.getLogger("subarr.mediaserver")


def refresh(path):
    _plex(path)
    _jellyfin(path)


def _plex(path):
    url = (settings.get("plex_url") or "").rstrip("/")
    token = settings.get("plex_token")
    if not (url and token and path):
        return
    folder = os.path.dirname(settings.map_path(path, "plex_path_mappings"))
    headers = {"X-Plex-Token": token, "Accept": "application/json"}
    try:
        secs = httpx.get(f"{url}/library/sections", headers=headers, timeout=15).json()
        for d in secs.get("MediaContainer", {}).get("Directory", []):
            for loc in d.get("Location", []):
                root = loc.get("path", "").rstrip("/")
                if root and (folder == root or folder.startswith(root + "/")):
                    httpx.get(f"{url}/library/sections/{d['key']}/refresh",
                              params={"path": folder}, headers=headers, timeout=15)
                    return
    except (httpx.HTTPError, ValueError) as e:
        log.warning("plex refresh failed: %s", e.__class__.__name__)


def _jellyfin(path):
    url = (settings.get("jellyfin_url") or "").rstrip("/")
    key = settings.get("jellyfin_api_key")
    if not (url and key and path):
        return
    # Jellyfin sees the same files as Plex in most setups; reuse the Plex path mappings
    jpath = settings.map_path(path, "plex_path_mappings")
    try:
        httpx.post(f"{url}/Library/Media/Updated", headers={"X-Emby-Token": key},
                   json={"Updates": [{"Path": jpath, "UpdateType": "Modified"}]}, timeout=15)
    except httpx.HTTPError as e:
        log.warning("jellyfin refresh failed: %s", e.__class__.__name__)
