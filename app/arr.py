"""Thin read-only clients for the Sonarr and Radarr v3 APIs. Subarr never changes anything in Sonarr/Radarr."""
import httpx

from . import settings


class ArrError(Exception):
    pass


class ArrClient:
    app = ""

    def __init__(self, url=None, api_key=None):
        self.url = (url if url is not None else settings.get(f"{self.app}_url") or "").rstrip("/")
        self.api_key = api_key if api_key is not None else settings.get(f"{self.app}_api_key") or ""

    @property
    def configured(self):
        return bool(self.url and self.api_key)

    def _req(self, method, path, **kw):
        if not self.configured:
            raise ArrError(f"{self.app.title()} is not configured")
        try:
            r = httpx.request(method, f"{self.url}/api/v3{path}",
                              headers={"X-Api-Key": self.api_key}, timeout=kw.pop("timeout", 60), **kw)
        except httpx.HTTPError as e:
            raise ArrError(f"{self.app.title()} unreachable: {e.__class__.__name__}") from None
        if r.status_code >= 400:
            raise ArrError(f"{self.app.title()} {method} {path} returned HTTP {r.status_code}")
        if not r.content:
            return None
        try:
            return r.json()
        except ValueError:
            return None

    def get(self, path, **params):
        return self._req("GET", path, params=params or None)

    def status(self):
        return self.get("/system/status")

    def tags(self):
        return self.get("/tag") or []


class Sonarr(ArrClient):
    app = "sonarr"

    def items(self):
        return self.get("/series") or []

    def files(self, sid):
        return self.get("/episodefile", seriesId=sid) or []

    def episodes(self, sid):
        return self.get("/episode", seriesId=sid) or []


class Radarr(ArrClient):
    app = "radarr"

    def items(self):
        return self.get("/movie") or []

    def files(self, mid):
        return self.get("/moviefile", movieId=mid) or []


def client(app, url=None, api_key=None):
    return {"sonarr": Sonarr, "radarr": Radarr}[app](url, api_key)


def configured_apps():
    return [a for a in ("sonarr", "radarr") if client(a).configured]
