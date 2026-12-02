"""Bazarr client (API of Bazarr 1.6: the one its own web pages use).

Subarr uses Bazarr to replace a bad subtitle with a better human-made one before it falls back to Whisper:
  - candidates:  GET  /api/providers/episodes?episodeid=   (or /providers/movies?radarrid=)
  - download:    POST /api/providers/episodes               (one candidate, by its search-result ID)
  - history:     GET  /api/episodes/history?episodeid=      (who downloaded which file: provider + subs_id)
  - blacklist:   POST /api/episodes/blacklist               (Bazarr deletes the file, never picks it again,
                                                             and immediately searches for another one itself)
"""
import logging
import os

import httpx

from . import settings

log = logging.getLogger("subarr.bazarr")


class BazarrError(Exception):
    pass


class Bazarr:
    def __init__(self, url=None, api_key=None):
        self.url = (url if url is not None else settings.get("bazarr_url") or "").rstrip("/")
        self.api_key = api_key if api_key is not None else settings.get("bazarr_api_key") or ""

    @property
    def configured(self):
        return bool(self.url and self.api_key)

    def _req(self, method, path, timeout=60, **kw):
        if not self.configured:
            raise BazarrError("Bazarr is not configured")
        try:
            r = httpx.request(method, f"{self.url}/api/{path}", headers={"X-API-KEY": self.api_key},
                              timeout=timeout, **kw)
        except httpx.HTTPError as e:
            raise BazarrError(f"Bazarr unreachable: {e.__class__.__name__}") from None
        if r.status_code == 401:
            raise BazarrError("Bazarr rejected the API key")
        if r.status_code >= 400:
            msg = r.text.strip().strip('"')[:200] if r.text else ""
            raise BazarrError(f"Bazarr {path} returned HTTP {r.status_code}" + (f": {msg}" if msg else ""))
        if not r.content:
            return None
        try:
            return r.json()
        except ValueError:
            return None

    def status(self):
        return (self._req("GET", "system/status") or {}).get("data", {})

    # -------------------------------------------------------------- episodes & movies, same shape
    @staticmethod
    def _kind(app):
        return ("episodes", "episodeid") if app == "sonarr" else ("movies", "radarrid")

    def candidates(self, app, media_id):
        """Manual search: every subtitle Bazarr's providers offer, best score first. Can take a while."""
        kind, key = self._kind(app)
        data = self._req("GET", f"providers/{kind}", params={key: media_id}, timeout=300) or {}
        out = data.get("data", []) if isinstance(data, dict) else []
        return sorted(out, key=lambda c: -(float(c.get("score") or 0)))

    def download(self, app, series_id, media_id, cand):
        kind, key = self._kind(app)
        form = {"hi": cand.get("hearing_impaired") or "False", "forced": cand.get("forced") or "False",
                "original_format": "False", "provider": cand.get("provider") or "",
                "subtitle": cand.get("subtitle") or ""}
        if app == "sonarr":
            form.update(seriesid=series_id, episodeid=media_id)
        else:
            form.update(radarrid=media_id)
        self._req("POST", f"providers/{kind}", data=form, timeout=300)

    def history(self, app, media_id):
        kind, key = self._kind(app)
        data = self._req("GET", f"{kind}/history", params={key: media_id, "length": 50}) or {}
        return data.get("data", []) if isinstance(data, dict) else []

    def downloaded_by_bazarr(self, app, media_id, sub_path):
        """The history entry for the file at sub_path, if Bazarr downloaded it (and hasn't blacklisted it)."""
        name = os.path.basename(sub_path)
        for h in self.history(app, media_id):
            if h.get("provider") and h.get("subs_id") and not h.get("blacklisted") and \
                    os.path.basename(h.get("subtitles_path") or "") == name:
                return h
        return None

    def blacklist(self, app, series_id, media_id, hist):
        """Blacklist (and delete) a subtitle Bazarr downloaded. Bazarr then searches for another one by itself."""
        kind, key = self._kind(app)
        lang = hist.get("language") or {}
        form = {"provider": hist["provider"], "subs_id": hist["subs_id"],
                "language": lang.get("code2") if isinstance(lang, dict) else str(lang).split(":")[0],
                "subtitles_path": hist["subtitles_path"]}
        if app == "sonarr":
            form.update(seriesid=series_id, episodeid=media_id)
        else:
            form.update(radarrid=media_id)
        self._req("POST", f"{kind}/blacklist", data=form, timeout=300)
