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
    def __init__(self, msg, status=None):
        super().__init__(msg)
        self.status = status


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
            raise BazarrError(f"Bazarr {path} returned HTTP {r.status_code}" + (f": {msg}" if msg else ""), r.status_code)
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

    # -------------------------------------------------------------- languages profile
    def profiles(self):
        data = self._req("GET", "system/languages/profiles") or []
        return data if isinstance(data, list) else data.get("data", []) if isinstance(data, dict) else []

    def pick_profile(self, code2, code3, wanted=""):
        """The languages profile to give a show: the one named in Settings, else one that's only your
        language, else the smallest one that includes it. None if no profile has your language."""
        profs = self.profiles()
        if wanted:
            w = str(wanted).strip().lower()
            for p in profs:
                if str(p.get("profileId")) == w or (p.get("name") or "").strip().lower() == w:
                    return p
        codes = {code2, code3} - {None, ""}

        def langs(p):
            return {(i.get("language") or "").lower() for i in p.get("items") or []}
        mine = [p for p in profs if langs(p) & codes]
        if not mine:
            return None
        return sorted(mine, key=lambda p: (not langs(p) <= codes, len(langs(p)), p.get("profileId") or 0))[0]

    def entry(self, app, item_id):
        """Bazarr's own record of the show/movie ({} if Bazarr doesn't have it)."""
        kind, key = ("series", "seriesid[]") if app == "sonarr" else ("movies", "radarrid[]")
        rows = (self._req("GET", kind, params={key: item_id}) or {}).get("data") or []
        return rows[0] if rows else {}

    def ensure_profile(self, app, item_id, code2, code3, wanted=""):
        """Make sure Bazarr can search this show/movie: it must know it and it needs a languages profile with
        your language. Fixes what it can and says what it did ('' if nothing was needed)."""
        kind = "series" if app == "sonarr" else "movies"
        did = []
        row = self.entry(app, item_id)
        if not row:
            key = "seriesid" if app == "sonarr" else "radarrid"
            self._req("PATCH", kind, data={key: item_id, "action": "sync"})
            row = self.entry(app, item_id)
            if not row:
                raise BazarrError(f"Bazarr doesn't have this {'show' if app == 'sonarr' else 'movie'} yet, even after "
                                  f"asking it to sync from {'Sonarr' if app == 'sonarr' else 'Radarr'}")
            did.append("added it to Bazarr")
        if not row.get("profileId"):
            prof = self.pick_profile(code2, code3, wanted)
            if not prof:
                raise BazarrError("Bazarr has no languages profile with your language: create one in Bazarr → "
                                  "Settings → Languages, then try again")
            key = "seriesid" if app == "sonarr" else "radarrid"
            self._req("POST", kind, data={key: item_id, "profileid": str(prof["profileId"])})
            did.append(f"set its Bazarr languages profile to “{prof.get('name') or prof['profileId']}”")
        return " and ".join(did)

    def scan_disk(self, app, item_id):
        """Ask Bazarr to re-read the subtitle files of a show/movie, so it sees what Subarr wrote or removed."""
        kind, key = ("series", "seriesid") if app == "sonarr" else ("movies", "radarrid")
        self._req("PATCH", kind, data={key: item_id, "action": "scan-disk"})

    def explain_search_error(self, app, item_id, err):
        """Bazarr's manual search crashed (HTTP 500): find the usual reason, in words you can act on."""
        if "Path mapping" in str(err) or "file not found" in str(err).lower():
            return ("Bazarr can't find the video file: check Bazarr's path mappings and that the folder is "
                    "mounted in Bazarr's container (Bazarr → System → Status lists folders it can't reach)")
        kind, key = ("series", "seriesid[]") if app == "sonarr" else ("movies", "radarrid[]")
        what = "show" if app == "sonarr" else "movie"
        try:
            rows = (self._req("GET", kind, params={key: item_id}) or {}).get("data") or []
        except BazarrError:
            rows = None
        if rows == []:
            return (f"Bazarr doesn't have this {what} yet: let Bazarr sync with "
                    f"{'Sonarr' if app == 'sonarr' else 'Radarr'} (Bazarr → System → Tasks), then try again")
        if rows and not rows[0].get("profileId"):
            return (f"this {what} has no languages profile in Bazarr, so Bazarr can't search for it: "
                    f"open it in Bazarr, set a languages profile, then try again")
        return (f"Bazarr hit an error searching for this {what} ({err}). Bazarr → System → Logs has the "
                f"details; often it's a subtitle provider failing or Bazarr not being able to read the file")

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
