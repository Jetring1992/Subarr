"""Subarr web app."""
import json
import logging
import os
import re
import time
from contextlib import asynccontextmanager
from datetime import datetime
from html import escape

from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

from . import arr, asr, auth, bazarr, db, languages, notify, peer, settings, vocab, writer
from .engine import JOB_NAMES, engine, job_text

__version__ = "0.19.0"

logging.basicConfig(level=os.environ.get("LOG_LEVEL", "INFO"),
                    format="%(asctime)s %(levelname)s %(name)s: %(message)s")

HERE = os.path.dirname(__file__)


@asynccontextmanager
async def lifespan(_app):
    db.conn()
    settings.ensure_bootstrap()
    if os.environ.get("SUBARR_NO_WORKER") != "1":
        engine.start()
    yield


app = FastAPI(title="Subarr", docs_url=None, redoc_url=None, openapi_url=None, lifespan=lifespan)
app.mount("/static", StaticFiles(directory=os.path.join(HERE, "static")), name="static")
templates = Jinja2Templates(directory=os.path.join(HERE, "templates"))

STATUS = {
    "in_sync": ("In sync", "ok"),
    "fixed": ("Re-timed", "ok"),
    "generated": ("Generated", "ok"),
    "trusted": ("Disc subs (trusted)", "ok"),
    "replaced": ("Replaced via Bazarr", "ok"),
    "bazarr_queued": ("Asking Bazarr…", "rep"),
    "bazarr_wait": ("Waiting for Bazarr", "rep"),
    "out_of_sync": ("Out of sync", "miss"),
    "bad": ("Can't be fixed", "miss"),
    "missing": ("Missing", "miss"),
    "review": ("Needs review", "rev"),
    "image_only": ("Picture subs only", "rev"),
    "gen_queued": ("Generating…", "rep"),
    "error": ("Error", "gave"),
    "unchecked": ("Not checked", "off"),
    "ignored": ("Left alone", "off"),
}
RESYNC = ("out_of_sync",)                      # Fix all: re-time these
NEEDS_NEW = ("bad", "missing", "image_only")    # Generate all: these need a new subtitle

TABS = {
    "out_of_sync": ("Out of sync", ("out_of_sync", "bad")),
    "missing": ("Missing", ("missing",)),
    "review": ("Needs review", ("review", "image_only", "error")),
    "generating": ("Replacing", ("gen_queued", "bazarr_queued", "bazarr_wait")),
    "fixed": ("Fixed", ("fixed", "generated", "replaced")),
}


def ago(ts):
    if not ts:
        return "Never"
    d = time.time() - ts
    if d < 0:
        d = -d
        if d < 3600:
            return f"in {int(d // 60)} min"
        if d < 86400:
            return f"in {int(d // 3600)} h"
        return f"in {int(d // 86400)} d"
    if d < 60:
        return "just now"
    if d < 3600:
        return f"{int(d // 60)} min ago"
    if d < 86400:
        return f"{int(d // 3600)} h ago"
    return f"{int(d // 86400)} d ago"


templates.env.filters["ago"] = ago
templates.env.filters["jload"] = lambda s: db.jload(s, {}) or {}
templates.env.filters["dt"] = lambda ts: datetime.fromtimestamp(ts).strftime("%b %d, %H:%M") if ts else ""
templates.env.filters["langname"] = languages.name
templates.env.filters["basename"] = lambda p: os.path.basename(p or "")
templates.env.filters["mmss"] = lambda t: f"{int(t // 60)}:{int(t % 60):02d}" if t is not None else ""
templates.env.globals["STATUS"] = STATUS
templates.env.globals["TABS"] = TABS
templates.env.globals["version"] = __version__
templates.env.globals["lang_choices"] = languages.choices
# Regenerate menu: biggest first. "next bigger than the one used" is marked as the suggestion.
REGEN_MODELS = [("large-v3", "Most accurate; best for translating"), ("large-v3-turbo", "Nearly as good, faster"),
                ("small", "Quickest")]
LADDER = ["tiny", "base", "small", "medium", "large-v3-turbo", "large-v3"]


def suggest_model(used):
    try:
        i = LADDER.index(used)
    except ValueError:
        return "large-v3-turbo"
    nxt = [m for m in LADDER[i + 1:] if m in dict(REGEN_MODELS)]
    return nxt[0] if nxt else ""


templates.env.globals["REGEN_MODELS"] = REGEN_MODELS
templates.env.globals["default_model"] = lambda: asr.generate_model()
templates.env.globals["suggest_model"] = suggest_model


# ------------------------------------------------------------------ middleware

PUBLIC = ("/static/", "/api/health", "/login", "/setup", "/favicon.ico")


@app.middleware("http")
async def security(request: Request, call_next):
    path = request.url.path
    method = request.method
    request.state.user = None
    request.state.csrf = request.cookies.get(auth.CSRF_COOKIE) or auth.new_csrf()

    if path.startswith("/api/webhook/"):
        if not auth.api_key_ok(request):
            return JSONResponse({"error": "invalid api key"}, status_code=401)
    elif path.startswith(PUBLIC):
        if path == "/setup" and auth.has_user():
            return RedirectResponse("/login", 303)
    elif path.startswith("/api/") and auth.api_key_ok(request):
        request.state.user = "api"
    else:
        if settings.get("auth_method") != "external" and not auth.has_user():
            return RedirectResponse("/setup", 303) if not path.startswith("/api/") else \
                JSONResponse({"error": "setup required"}, status_code=401)
        user = auth.browser_user(request)
        if user is None:
            if settings.get("auth_method") == "basic":
                return Response("Login required", 401, {"WWW-Authenticate": 'Basic realm="Subarr"'})
            if path.startswith("/api/"):
                return JSONResponse({"error": "login required"}, status_code=401)
            return RedirectResponse("/login", 303)
        request.state.user = user
        if method not in ("GET", "HEAD", "OPTIONS") and path.startswith("/api/") and not auth.csrf_ok(request):
            return JSONResponse({"error": "bad csrf token"}, status_code=403)

    response = await call_next(request)
    if not request.cookies.get(auth.CSRF_COOKIE):
        response.set_cookie(auth.CSRF_COOKIE, request.state.csrf, samesite="strict", httponly=False,
                            secure=request.url.scheme == "https", max_age=auth.SESSION_AGE)
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Referrer-Policy"] = "same-origin"
    response.headers["Content-Security-Policy"] = (
        "default-src 'self'; img-src 'self' data:; style-src 'self' 'unsafe-inline'; "
        "script-src 'self'; frame-ancestors 'none'; form-action 'self'; base-uri 'self'")
    return response


@app.exception_handler(Exception)
async def crash_page(request: Request, exc: Exception):
    logging.getLogger("subarr").exception("error on %s", request.url.path)
    msg = f"{exc.__class__.__name__}: {exc}"[:500]
    if request.url.path.startswith("/api/"):
        return JSONResponse({"error": msg}, status_code=500)
    return HTMLResponse(f"""<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Error · Subarr</title><link rel="stylesheet" href="/static/style.css"></head><body>
<div class="card authbox"><div class="brand"><img src="/static/logo.svg" alt="" style="width:40px;height:40px"> Subarr</div>
<h2>Something went wrong on this page</h2><p class="sub">Send this to the developer:</p>
<code style="white-space:pre-wrap;overflow-wrap:anywhere;background:#0f1114;border:1px solid #2f3540;padding:10px;border-radius:8px">{escape(request.url.path)}\n{escape(msg)}</code>
<a class="btn" href="/" style="justify-content:center">Back to Subarr</a></div></body></html>""", status_code=500)


# ------------------------------------------------------------------ page helpers

def counts():
    c = {r["status"]: r["n"] for r in db.q(
        "SELECT status, COUNT(*) n FROM files GROUP BY status")}
    for tab, (_, sts) in TABS.items():
        c["tab_" + tab] = sum(c.get(s, 0) for s in sts)
    c["series"] = (db.q1("SELECT COUNT(*) n FROM items WHERE app='sonarr'") or {}).get("n", 0)
    c["movies"] = (db.q1("SELECT COUNT(*) n FROM items WHERE app='radarr'") or {}).get("n", 0)
    c["files"] = sum(v for k, v in c.items() if k in STATUS)
    return c


GOODS = ("in_sync", "fixed", "replaced", "generated", "trusted")


def job_label(job):
    names = {"full_scan": "Syncing library", "check": "Checking", "check_now": "Checking", "fix_now": "Fixing",
             "generate": "Generating", "generate_now": "Generating", "sync_item": "Syncing", "restore": "Restoring",
             "tidy": "Tidying subtitles", "tidy_now": "Removing other subtitles", "bazarr_now": "Asking Bazarr",
             "check_deep": "Checking thoroughly", "refine_file": "Fine-tuning line timing",
             "bazarr": "Asking Bazarr", "survey_item": "Checking"}
    if not job:
        return ""
    text = job_text(job)
    first = JOB_NAMES.get(job[0], "")
    return names.get(job[0], first) + text[len(first):] if first and text.startswith(first) else text


def render(request, name, **ctx):
    base = {
        "request": request,
        "path": request.url.path,
        "counts": counts(),
        "csrf": request.state.csrf,
        "dry_run": settings.get("dry_run"),
        "apps": {a: arr.client(a).configured for a in ("sonarr", "radarr")},
        "bazarr_on": bazarr.Bazarr().configured,
        "dubbarr_on": peer.configured(),
        "next_scan": engine.next_full_scan,
        "busy": engine.current is not None,
        "current": job_label(engine.current),
        "queued": engine.queue_size(),
        "paused": engine.paused,
        "scheduled": engine.waiting_for_schedule(),
        "user": request.state.user,
        "auth_method": settings.get("auth_method"),
        "target": languages.name(languages.primary()),
    }
    base.update(ctx)
    return templates.TemplateResponse(request, name, base)


async def body(request):
    try:
        data = await request.json()
    except ValueError:
        data = {}
    return data if isinstance(data, dict) else {}


def ids_of(data):
    out = []
    for v in (data.get("ids") or [])[:20000]:
        try:
            out.append(int(v))
        except (TypeError, ValueError):
            pass
    return out


def app_of(data):
    a = data.get("app")
    return a if a in ("sonarr", "radarr") else None


# ------------------------------------------------------------------ auth pages

def _login_cookie(resp, request, user):
    resp.set_cookie(auth.SESSION_COOKIE, auth.make_session(user), httponly=True, samesite="lax",
                    secure=request.url.scheme == "https", max_age=auth.SESSION_AGE)


@app.get("/setup", response_class=HTMLResponse)
def setup_page(request: Request):
    return templates.TemplateResponse(request, "setup.html", {"request": request, "error": None,
                                                              "csrf": request.state.csrf})


@app.post("/setup")
async def setup_post(request: Request):
    form = await request.form()
    if not auth.csrf_ok(request, form.get("csrf")):
        return RedirectResponse("/setup", 303)
    user, pw, pw2 = (form.get("username") or "").strip(), form.get("password") or "", form.get("password2") or ""
    method = form.get("auth_method") if form.get("auth_method") in ("forms", "basic") else "forms"
    required = form.get("auth_required") if form.get("auth_required") in ("enabled", "disabled_for_local") else "enabled"
    error = None
    if len(user) < 1 or len(pw) < 8:
        error = "Pick a username and a password of at least 8 characters."
    elif pw != pw2:
        error = "The passwords don't match."
    if error:
        return templates.TemplateResponse(request, "setup.html", {"request": request, "error": error,
                                                                  "csrf": request.state.csrf})
    auth.create_user(user, pw)
    settings.set("auth_method", method)
    settings.set("auth_required", required)
    resp = RedirectResponse("/settings?welcome=1", 303)
    _login_cookie(resp, request, user)
    return resp


@app.get("/login", response_class=HTMLResponse)
def login_page(request: Request):
    if settings.get("auth_method") != "forms":
        return RedirectResponse("/", 303)
    return templates.TemplateResponse(request, "login.html", {"request": request, "error": None,
                                                              "csrf": request.state.csrf})


@app.post("/login")
async def login_post(request: Request):
    form = await request.form()
    ip = request.client.host if request.client else ""
    ctx = {"request": request, "csrf": request.state.csrf}
    if not auth.csrf_ok(request, form.get("csrf")):
        return templates.TemplateResponse(request, "login.html", {**ctx, "error": "Session expired, try again."})
    if auth.rate_limited(ip):
        return templates.TemplateResponse(request, "login.html", {**ctx, "error": "Too many attempts. Wait 5 minutes."},
                                          status_code=429)
    user = (form.get("username") or "").strip()
    if not auth.check_credentials(user, form.get("password") or ""):
        auth.record_failure(ip)
        return templates.TemplateResponse(request, "login.html", {**ctx, "error": "Wrong username or password."},
                                          status_code=401)
    resp = RedirectResponse("/", 303)
    _login_cookie(resp, request, user)
    return resp


@app.post("/logout")
async def logout(request: Request):
    form = await request.form()
    resp = RedirectResponse("/login", 303)
    if auth.csrf_ok(request, form.get("csrf")):
        resp.delete_cookie(auth.SESSION_COOKIE)
    return resp


# ------------------------------------------------------------------ pages

@app.get("/")
def home():
    return RedirectResponse("/series", 303)


BAR_GROUP = {"in_sync": "g", "fixed": "g", "generated": "g", "trusted": "g", "replaced": "g", "gen_queued": "b",
             "bazarr_queued": "b", "bazarr_wait": "b",
             "review": "y", "image_only": "y", "error": "y", "unchecked": "y"}
STATE_NAMES = {"green": "All good", "red": "Out of sync / missing", "yellow": "Needs a look", "none": "Not checked"}
FLAG_NAMES = {"resync": "Needs re-sync", "gen": "Needs a new subtitle"}
REPORT = [  # (label, statuses, colour, where clicking goes)
    ("Good", ("in_sync", "fixed", "generated", "trusted", "replaced"), "ok", "/queue?tab=fixed"),
    ("Out of sync", ("out_of_sync",), "miss", "/queue?tab=out_of_sync"),
    ("Can't be fixed", ("bad",), "miss", "/queue?tab=out_of_sync"),
    ("Missing", ("missing",), "miss", "/queue?tab=missing"),
    ("Can't read", ("image_only", "error"), "rev", "/queue?tab=review"),
    ("Needs review", ("review",), "rev", "/queue?tab=review"),
    ("Replacing", ("gen_queued", "bazarr_queued", "bazarr_wait"), "rep", "/queue?tab=generating"),
    ("Not checked", ("unchecked",), "off", ""),
]


def library(request, app_name, page_title):
    qp = request.query_params
    q = (qp.get("q") or "").strip().lower()
    state = qp.get("state") or ""
    show = qp.get("show") or "all"
    view = qp.get("view") or request.cookies.get("subarr_view") or "posters"
    view = view if view in ("posters", "table") else "posters"
    items = db.q("SELECT * FROM items WHERE app=? ORDER BY sort_title", (app_name,))
    total = len(items)
    states = {k: sum(1 for i in items if i["state"] == k) for k in STATE_NAMES}
    if q:
        items = [i for i in items if q in (i["title"] or "").lower()]
    for i in items:
        sm = db.jload(i["summary"], {}) or {}
        i["n_fix"] = sum(sm.get(k, 0) for k in RESYNC)
        i["n_gen"] = sum(sm.get(k, 0) for k in NEEDS_NEW)
    flags = {"resync": sum(1 for i in items if i["n_fix"]), "gen": sum(1 for i in items if i["n_gen"])}
    if state in states:
        items = [i for i in items if i["state"] == state]
    elif state == "resync":
        items = [i for i in items if i["n_fix"]]
    elif state == "gen":
        items = [i for i in items if i["n_gen"]]
    if show == "monitored":
        items = [i for i in items if i["enabled"]]
    elif show == "unmonitored":
        items = [i for i in items if not i["enabled"]]
    # Sonarr-style bar under each poster: share of files in sync / generating / unsure / bad
    agg = {}
    for r in db.q("SELECT item_id, status, COUNT(*) n FROM files WHERE app=? AND status!='ignored' "
                  "GROUP BY item_id, status", (app_name,)):
        agg.setdefault(r["item_id"], {})[r["status"]] = r["n"]
    for i in items:
        i["s"] = db.jload(i["summary"], {}) or {}
        i["m"] = db.jload(i["meta"], {}) or {}
        st = agg.get(i["item_id"], {})
        tot = sum(st.values())
        parts = {}
        for k, n in st.items():
            parts[BAR_GROUP.get(k, "r")] = parts.get(BAR_GROUP.get(k, "r"), 0) + n
        i["bar"] = [(c, round(parts[c] * 100 / tot, 1)) for c in ("g", "b", "y", "r") if c in parts] if tot else []
        i["good"], i["total"] = parts.get("g", 0), tot
        i["tip"] = f"{parts.get('g', 0)} of {tot} files have good {languages.name(languages.primary())} subtitles" \
            if tot else "No files checked yet"
    stats = {k: sum(c for i in db.q("SELECT summary FROM items WHERE app=?", (app_name,))
                    for kk, c in (db.jload(i["summary"], {}) or {}).items() if kk in sts)
             for k, sts in (("bad", ("out_of_sync", "bad")), ("missing", ("missing",)),
                            ("generating", ("gen_queued", "bazarr_queued", "bazarr_wait")), ("review", ("review", "image_only", "error")))}
    fc = {r["status"]: r["n"] for r in db.q("SELECT status, COUNT(*) n FROM files WHERE app=? GROUP BY status",
                                              (app_name,))}
    report = [(label, sum(fc.get(s, 0) for s in sts), cls, link) for label, sts, cls, link in REPORT]
    resp = render(request, "library.html", app_name=app_name, page_title=page_title, items=items[:3000],
                  total=total, q=q, state=state, show=show, view=view, states=states, stats=stats,
                  state_names=STATE_NAMES, flags=flags, flag_names=FLAG_NAMES, report=report,
                  report_files=sum(fc.values()))
    if qp.get("view"):
        resp.set_cookie("subarr_view", view, samesite="lax", max_age=365 * 86400)
    return resp


@app.get("/series", response_class=HTMLResponse)
def series(request: Request):
    return library(request, "sonarr", "Series")


@app.get("/movies", response_class=HTMLResponse)
def movies(request: Request):
    return library(request, "radarr", "Movies")


@app.get("/item/{app_name}/{item_id}", response_class=HTMLResponse)
def item_page(request: Request, app_name: str, item_id: int):
    item = db.q1("SELECT * FROM items WHERE app=? AND item_id=?", (app_name, item_id))
    if not item:
        return RedirectResponse("/", 303)
    item["m"] = db.jload(item["meta"], {}) or {}
    files = db.q("SELECT * FROM files WHERE app=? AND item_id=? ORDER BY season DESC, episode DESC", (app_name, item_id))
    if not files and item["file_count"]:
        engine.enqueue("sync_item", app_name, item_id)  # unmonitored: list its files so single ones can be checked
    changes = {c["file_id"]: c for c in db.q("SELECT * FROM changes WHERE app=? AND item_id=? AND status='active' "
                                              "ORDER BY id", (app_name, item_id))}
    seasons = {}
    for f in files:
        f["v"] = db.jload(f["verdict"], {}) or {}
        f["src"] = db.jload(f["source"], {}) or {}
        f["change"] = changes.get(f["file_id"])
        seasons.setdefault(f["season"] if app_name == "sonarr" else 0, []).append(f)

    for f in files:
        m = f["src"].get("model")
        if not m and f["src"].get("kind") in ("generated", "realigned"):
            hit = re.search(r"([\w.-]+) model", f.get("detail") or "")
            m = hit.group(1) if hit else ""
        f["model"] = m or ""
        f["ours"] = f["src"].get("kind") in ("generated", "realigned")

    def groups(fs):
        return {"regen": [f["file_id"] for f in fs if f.get("ours") and f["status"] in ("generated", "fixed")],
                "all": [f["file_id"] for f in fs],
                "fix": [f["file_id"] for f in fs if f["status"] in RESYNC],
                "gen": [f["file_id"] for f in fs if f["status"] in NEEDS_NEW],
                "good": [f["file_id"] for f in fs if f["status"] in GOODS and f.get("extras") != 0],
                "extras": sum(f.get("extras") or 0 for f in fs if f["status"] in GOODS)}
    bulk = {k: groups(v) for k, v in seasons.items()}
    bulk["show"] = groups(files)
    log = db.q("SELECT * FROM activity WHERE app=? AND item_id=? ORDER BY id DESC LIMIT 30", (app_name, item_id))
    dubs = peer.files(app_name, item_id) if peer.configured() else {}
    for f in files:
        f["dub"] = dubs.get(int(f["file_id"])) or {}
    item["anime_why"] = engine.anime_reason(item)
    auto_item = dict(item, anime=None)
    item["anime_auto"] = engine.anime_reason(auto_item)
    return render(request, "item.html", keep_sdh=settings.get("keep_sdh_forced"), tol=float(settings.get("sync_tolerance") or 0.35), item=item, app_name=app_name, seasons=seasons, log=log, bulk=bulk,
                  dubbarr_link=peer.link(f"/item/{app_name}/{item_id}") if peer.configured() else "",
                  s=item["s"] if "s" in item else db.jload(item["summary"], {}) or {})


@app.get("/queue", response_class=HTMLResponse)
def queue_page(request: Request):
    tab = request.query_params.get("tab") or "out_of_sync"
    if tab not in TABS:
        tab = "out_of_sync"
    sts = TABS[tab][1]
    rows = db.q(f"SELECT f.*, i.title FROM files f JOIN items i ON i.app=f.app AND i.item_id=f.item_id "
                f"WHERE f.status IN ({','.join('?' * len(sts))}) ORDER BY f.updated_at DESC LIMIT 1000", sts)
    for r in rows:
        r["v"] = db.jload(r["verdict"], {}) or {}
    return render(request, "queue.html", tab=tab, rows=rows)


@app.get("/activity", response_class=HTMLResponse)
def activity_page(request: Request):
    rows = db.q("SELECT * FROM activity ORDER BY id DESC LIMIT 300")
    titles = {(i["app"], i["item_id"]): i["title"] for i in db.q("SELECT app, item_id, title FROM items")}
    for r in rows:
        r["item_title"] = titles.get((r["app"], r["item_id"]))
    return render(request, "activity.html", rows=rows)


def _media_writable():
    for r in db.q("SELECT path FROM files WHERE path IS NOT NULL LIMIT 20"):
        d = os.path.dirname(settings.map_path(r["path"]))
        if os.path.isdir(d):
            return os.access(d, os.W_OK)
    return os.path.isdir("/media") and os.access("/media", os.W_OK)


@app.get("/settings", response_class=HTMLResponse)
def settings_page(request: Request):
    base = str(request.base_url).rstrip("/")
    return render(request, "settings.html", s=settings.all_public(), base_url=base, media_writable=_media_writable(),
                  whisper_ok=asr.available(), cuda=asr.cuda_ok(), models=asr.MODELS, gen_models=asr.GEN_MODELS,
                  username=(db.q1("SELECT username FROM users") or {}).get("username", ""),
                  events=notify.EVENTS, welcome=request.query_params.get("welcome"))


# ------------------------------------------------------------------ JSON API

@app.get("/api/health")
def health():
    return {"status": "ok"}


LANE_INFO = {
    "urgent": ("Your clicks", "Buttons you pressed. Run first, whatever the schedule or pause."),
    "sync": ("Library syncs", "Reading shows, movies and files from Sonarr/Radarr. Quick; not limited by the schedule."),
    "light": ("Checks and fixes", "Sync checks, re-timing, Bazarr and clean-up for monitored titles. Follow the schedule."),
    "heavy": ("Generating", "Whisper making new subtitles. Follows the generation hours."),
}


def tasks_state():
    lanes = []
    for name, jobs, total in engine.snapshot(200):
        title, note = LANE_INFO[name]
        kinds = sorted(engine.kinds(name).items(), key=lambda kv: -kv[1])
        rows = []
        for jid, job in jobs:
            model = None
            if job[0] == "generate_now":
                model = job[3] if len(job) > 3 else None
            elif job[0] == "generate":
                model = job[4] if len(job) > 4 else None
            rows.append({"id": jid, "kind": job[0], "label": job_text(job),
                         "gen": job[0] in ("generate", "generate_now"), "model": model or ""})
        lanes.append({"lane": name, "title": title, "note": note, "total": total, "jobs": rows,
                      "kinds": [{"kind": k, "name": JOB_NAMES.get(k, k.replace("_", " ").capitalize()), "n": n}
                                for k, n in kinds]})
    now = None
    if engine.current is not None:
        now = {"label": job_label(engine.current), "for": int(time.time() - engine.current_since),
               "stopping": engine.stopping}
    t = datetime.now()
    return {"now": now, "lanes": lanes, "queued": engine.queue_size(), "paused": engine.paused,
            "checks_open": settings.checks_allowed(t), "gen_open": settings.generation_allowed(t)}


@app.get("/api/backups")
def api_backups():
    return writer.backup_usage()


@app.post("/api/backups/clear")
async def api_backups_clear(request: Request):
    data = await body(request)
    videos_only = data.get("what") == "videos"
    n, size = writer.clear_backups(videos_only)
    what = "original videos" if videos_only else "backups"
    db.log("info", f"Cleared {what}", f"Deleted {n} file(s), {size / 1e9:.2f} GB. Restore no longer works for them.")
    return {"ok": True, "deleted": n, "bytes": size}


@app.get("/api/tasks")
def api_tasks():
    return tasks_state()


@app.post("/api/tasks/{action}")
async def api_tasks_action(request: Request, action: str):
    data = await body(request)
    if action == "stop":
        return {"ok": engine.stop_current()}
    if action == "cancel":
        ids = [int(i) for i in data.get("ids") or [] if str(i).isdigit()]
        lane = data.get("lane") if data.get("lane") in engine.LANES else None
        kind = str(data.get("kind") or "") or None
        if not ids and not lane and not kind and not data.get("all"):
            return JSONResponse({"error": "nothing selected"}, 400)
        n = engine.cancel(ids=ids, lane=lane, kind=kind)
        if n and (len(ids) != 1):
            db.log("info", "Tasks cancelled", f"Dropped {n} waiting task(s). Scheduled scans and checks come back "
                   "on their own; anything you clicked needs clicking again.")
        return {"ok": True, "cancelled": n}
    if action == "next":
        return {"ok": engine.run_next(int(data.get("id") or 0))}
    if action == "model":
        model = str(data.get("model") or "")
        if model and model not in asr.MODELS:
            return JSONResponse({"error": "unknown model"}, 400)
        if not engine.set_model(int(data.get("id") or 0), model):
            return JSONResponse({"error": "That task already started or isn't a generation."}, 400)
        return {"ok": True}
    return JSONResponse({"error": "unknown action"}, 400)


@app.get("/tasks", response_class=HTMLResponse)
def page_tasks(request: Request):
    return render(request, "tasks.html", t=tasks_state())


@app.get("/api/status")
def api_status():
    last = db.q1("SELECT MAX(id) m FROM activity")
    return {"version": __version__, "busy": engine.current is not None, "current": job_label(engine.current),
            "queued": engine.queue_size(), "paused": engine.paused, "scheduled": engine.waiting_for_schedule(),
            "activity": (last or {}).get("m") or 0, "counts": counts(), "dry_run": settings.get("dry_run")}


@app.post("/api/scan")
async def api_scan(request: Request):
    engine.enqueue("full_scan")
    return {"ok": True}


@app.post("/api/pause")
async def api_pause(request: Request):
    data = await body(request)
    engine.paused = bool(data.get("paused"))
    return {"ok": True, "paused": engine.paused}


@app.post("/api/items/{action}")
async def api_items(request: Request, action: str):
    data = await body(request)
    app_name, ids = app_of(data), ids_of(data)
    if not app_name or not ids:
        return JSONResponse({"error": "nothing selected"}, 400)
    if action in ("enable", "disable"):
        for i in ids:
            db.x("UPDATE items SET enabled=? WHERE app=? AND item_id=?", (1 if action == "enable" else 0, app_name, i))
        if action == "enable":
            for i in ids:
                engine.enqueue("sync_item", app_name, i)
        else:
            for i in ids:
                engine.refresh_item(app_name, i)
        return {"ok": True}
    if action == "check":  # check every file of these items once (unmonitored: report only)
        for i in ids:
            db.x("UPDATE files SET status='unchecked' WHERE app=? AND item_id=? AND status='ignored'", (app_name, i))
            engine.enqueue("survey_item", app_name, i)
        return {"ok": True, "queued": len(ids)}
    if action == "sync":
        for i in ids:
            engine.enqueue("sync_item", app_name, i)
        return {"ok": True}
    if action in ("fix", "generate", "bazarr"):
        # Fix all: re-time out-of-sync files. Generate all: files missing a subtitle or that can't be fixed
        # (Bazarr first if connected, then Whisper with the chosen model).
        if settings.get("dry_run"):
            return JSONResponse({"error": "Dry run is on. Turn it off in Settings to let Subarr change files."}, 400)
        model = str(data.get("model") or "")
        if model and model not in asr.MODELS:
            return JSONResponse({"error": "Unknown model."}, 400)
        if action == "bazarr" and not bazarr.Bazarr().configured:
            return JSONResponse({"error": "Connect Bazarr in Settings first."}, 400)
        sts = RESYNC if action == "fix" else NEEDS_NEW
        rows = db.q(f"SELECT f.file_id, f.status, f.label, i.title FROM files f JOIN items i ON i.app=f.app AND "
                    f"i.item_id=f.item_id WHERE f.app=? AND f.item_id IN ({','.join('?' * len(ids))}) AND "
                    f"f.status IN ({','.join('?' * len(sts))})", (app_name, *ids, *sts))
        for r in rows:
            if action == "fix":
                engine.enqueue("fix_now", app_name, r["file_id"])
            elif action == "bazarr":   # Bazarr's subtitles, each checked by listening; nothing good -> stays red
                db.x("UPDATE files SET status='bazarr_queued', detail='Asking Bazarr for a better subtitle.' "
                     "WHERE app=? AND file_id=?", (app_name, r["file_id"]))
                engine.enqueue("bazarr_now", app_name, r["file_id"], False)
            else:                      # Whisper, with the chosen model
                db.x("UPDATE files SET status='gen_queued', detail=? WHERE app=? AND file_id=?",
                     ("Queued for generation" + (f" with the {model} model." if model else "."), app_name, r["file_id"]))
                engine.enqueue("generate_now", app_name, r["file_id"], model or None, False)
        for i in ids:
            engine.refresh_item(app_name, i)
        return {"ok": True, "queued": len(rows)}
    return JSONResponse({"error": "unknown action"}, 400)


# ------------------------------------------------------------------ the sister app (Dubbarr)

@app.get("/api/peer/hello")
def peer_hello():
    return {"app": peer.ME, "version": __version__, "features": ["subs_policy"]}


@app.get("/api/peer/subs_policy")
def peer_subs_policy():
    """For Dubbarr: which subtitle languages to keep when it remuxes. Subarr owns this choice."""
    return {"keep_all": not settings.get("subs_only_mine"), "languages": sorted(engine.keep_langs())}


@app.get("/api/peer/files")
def peer_files(app: str, item_id: int):
    """Subtitle status of every file of a show/movie, for Dubbarr's episode page."""
    if app not in ("sonarr", "radarr"):
        return JSONResponse({"error": "bad app"}, 400)
    out = {}
    for f in db.q("SELECT file_id, status, detail FROM files WHERE app=? AND item_id=?", (app, item_id)):
        label, cls = STATUS.get(f["status"], (f["status"], "off"))
        out[str(f["file_id"])] = {"status": f["status"], "label": label, "class": cls,
                                  "detail": (f["detail"] or "")[:300]}
    return {"files": out, "url": f"/item/{app}/{item_id}"}


@app.post("/api/peer/lock")
async def peer_lock(request: Request):
    data = await body(request)
    k, owner = str(data.get("key") or ""), str(data.get("owner") or "")
    if not k or not owner:
        return JSONResponse({"error": "key and owner"}, 400)
    if not peer.take(k, owner):
        return JSONResponse({"ok": False, "busy": True}, 409)
    return {"ok": True}


@app.post("/api/peer/unlock")
async def peer_unlock(request: Request):
    data = await body(request)
    peer.release(str(data.get("key") or ""), str(data.get("owner") or ""))
    return {"ok": True}


@app.post("/api/library/check")
async def api_library_check(request: Request):
    """Check All: every title in Series or Movies (or the ones given), once. Unmonitored ones: report only."""
    data = await body(request)
    app_name = app_of(data)
    if not app_name:
        return JSONResponse({"error": "bad app"}, 400)
    ids = ids_of(data) or [r["item_id"] for r in db.q("SELECT item_id FROM items WHERE app=?", (app_name,))]
    for i in ids:
        engine.enqueue("survey_item", app_name, i)
    return {"ok": True, "queued": len(ids)}


@app.post("/api/items/{app_name}/{item_id}/anime")
async def api_anime(request: Request, app_name: str, item_id: int):
    data = await request.json()
    mode = str(data.get("mode") or "auto")
    if mode not in ("auto", "on", "off"):
        return JSONResponse({"error": "mode must be auto, on or off"}, 400)
    db.x("UPDATE items SET anime=? WHERE app=? AND item_id=?",
         ({"auto": None, "on": 1, "off": 0}[mode], app_name, item_id))
    return {"ok": True}


@app.post("/api/items/{app_name}/{item_id}/words")
async def api_words(request: Request, app_name: str, item_id: int):
    data = await body(request)
    words = "\n".join(vocab.parse_list(str(data.get("words") or "")))
    db.x("UPDATE items SET words=? WHERE app=? AND item_id=?", (words, app_name, item_id))
    return {"ok": True, "count": len(vocab.parse_list(words))}


@app.post("/api/files/{action}")
async def api_files(request: Request, action: str):
    data = await body(request)
    app_name, ids = app_of(data), ids_of(data)
    if not app_name or not ids:
        return JSONResponse({"error": "nothing selected"}, 400)
    dry = settings.get("dry_run")
    model = str(data.get("model") or "")
    if action in ("fix", "generate", "bazarr", "replace", "regenerate") and dry:
        return JSONResponse({"error": "Dry run is on. Turn it off in Settings to let Subarr change files."}, 400)
    for fid in ids:
        if action == "check":
            db.x("UPDATE files SET status='unchecked' WHERE app=? AND file_id=? AND status='ignored'", (app_name, fid))
            engine.enqueue("check_now", app_name, fid)
        elif action == "deep":
            db.x("UPDATE files SET status='unchecked' WHERE app=? AND file_id=? AND status='ignored'", (app_name, fid))
            engine.enqueue("check_deep", app_name, fid)
        elif action == "fix":
            engine.enqueue("fix_now", app_name, fid)
        elif action == "generate":
            if model and model not in asr.MODELS:
                return JSONResponse({"error": "Unknown model."}, 400)
            db.x("UPDATE files SET status='gen_queued', detail=? WHERE app=? AND file_id=?",
                 ("Queued for generation" + (f" with the {model} model." if model else "."), app_name, fid))
            engine.enqueue("generate_now", app_name, fid, model or None, False)
        elif action == "regenerate":
            if model not in asr.MODELS:
                return JSONResponse({"error": "Pick a model."}, 400)
            db.x("UPDATE files SET status='gen_queued', detail=? WHERE app=? AND file_id=?",
                 (f"Queued: regenerating with the {model} model.", app_name, fid))
            engine.enqueue("generate_now", app_name, fid, model, True)
        elif action == "replace":
            f = db.q1("SELECT f.status, f.label, i.title FROM files f JOIN items i ON i.app=f.app AND "
                      "i.item_id=f.item_id WHERE f.app=? AND f.file_id=?", (app_name, fid))
            if f and f["status"] in NEEDS_NEW:
                engine.replace(app_name, fid, f"{f['title']} {f['label'] if app_name == 'sonarr' else ''}".strip(),
                               "you asked for it", manual=True, missing=f["status"] == "missing",
                               model=model if model in asr.MODELS else None)
        elif action == "bazarr":
            if not bazarr.Bazarr().configured:
                return JSONResponse({"error": "Connect Bazarr in Settings first."}, 400)
            db.x("UPDATE files SET status='bazarr_queued', detail='Asking Bazarr for a better subtitle.' "
                 "WHERE app=? AND file_id=?", (app_name, fid))
            engine.enqueue("bazarr_now", app_name, fid, False)
        elif action == "cleanup":
            if dry:
                return JSONResponse({"error": "Dry run is on: turn it off in Settings to change files."}, 400)
            engine.enqueue("tidy_now", app_name, fid)
        elif action == "ignore":
            db.x("UPDATE files SET status='ignored', detail='Left alone by you. Press Check to look at it again.' "
                 "WHERE app=? AND file_id=?", (app_name, fid))
        else:
            return JSONResponse({"error": "unknown action"}, 400)
    for r in db.q(f"SELECT DISTINCT item_id FROM files WHERE app=? AND file_id IN ({','.join('?' * len(ids))})",
                  (app_name, *ids)):
        engine.refresh_item(app_name, r["item_id"])
    return {"ok": True, "queued": len(ids)}


@app.post("/api/changes/{cid}/restore")
async def api_restore(cid: int):
    engine.enqueue("restore", cid)
    return {"ok": True}


SETTING_TYPES = {
    "sonarr_url": str, "sonarr_api_key": str, "radarr_url": str, "radarr_api_key": str,
    "auth_method": str, "auth_required": str, "dry_run": bool, "scan_interval_min": int, "path_mappings": str,
    "subtitle_language": str, "monitor_new": bool, "auto_fix": bool, "auto_generate_missing": bool, "auto_generate_bad": bool,
    "assume_untagged_sidecar": bool, "check_forced": bool, "trust_disc_subs": bool, "remove_bad_embedded": bool, "subs_only_mine": bool, "subs_also_keep": str, "clean_codes": bool, "keep_sdh_forced": bool, "refine_lines": bool,
    "bazarr_set_profile": bool, "bazarr_profile": str,
    "check_clips": int, "min_clips": int, "clip_seconds": int, "sync_tolerance": float, "skip_edges_sec": int,
    "whisper_device": str, "check_model": str, "generate_model": str, "cpu_threads": int, "quiet_hours": str,
    "check_hours": str, "check_days": list,
    "max_line_chars": int, "whisper_idle_minutes": int, "backup_days": int, "video_backup_days": int,
    "dubbarr_url": str, "dubbarr_api_key": str, "dubbarr_nodub": bool,
    "anime_detect": bool, "anime_auto_generate": bool, "anime_dub_tolerance": float,
    "bazarr_url": str, "bazarr_api_key": str, "bazarr_replace": bool, "bazarr_candidates": int,
    "bazarr_daily_limit": int, "notify_urls": str, "notify_events": list,
    "plex_url": str, "plex_token": str, "plex_path_mappings": str, "jellyfin_url": str, "jellyfin_api_key": str,
}
LIMITS = {"whisper_idle_minutes": (1, 240), "bazarr_candidates": (1, 10), "bazarr_daily_limit": (1, 1000), "scan_interval_min": (15, 10080), "check_clips": (3, 10), "min_clips": (2, 8), "clip_seconds": (15, 60),
          "skip_edges_sec": (0, 600), "cpu_threads": (0, 64), "max_line_chars": (20, 80), "backup_days": (1, 365), "video_backup_days": (1, 365)}


@app.post("/api/settings")
async def api_settings(request: Request):
    data = await body(request)
    errors = []
    before = {k: settings.get(k) for k in ("sonarr_url", "sonarr_api_key", "radarr_url", "radarr_api_key")}
    for k, typ in SETTING_TYPES.items():
        if k not in data or settings.env_value(k) is not None:
            continue
        v = data[k]
        if k in settings.SECRET_KEYS and (v is None or str(v).startswith("•") or str(v) == ""):
            continue  # unchanged secret
        try:
            if typ is bool:
                v = bool(v)
            elif typ is int:
                lo, hi = LIMITS.get(k, (0, 10 ** 6))
                v = max(lo, min(hi, int(v)))
            elif typ is float:
                v = max(0.1, min(2.0, float(v)))
            elif typ is list and k == "check_days":
                v = sorted({int(d) for d in v if str(d).isdigit() and 0 <= int(d) <= 6})
            elif typ is list:
                v = [e for e in v if e in notify.EVENTS]
            else:
                v = str(v).strip()[:4000]
        except (TypeError, ValueError):
            errors.append(k)
            continue
        if k.endswith("_url") and k != "notify_urls" and v and not re.match(r"^https?://", v):
            errors.append(k)
            continue
        if (k == "auth_method" and v not in ("forms", "basic", "external")) or \
           (k == "auth_required" and v not in ("enabled", "disabled_for_local")) or \
           (k == "check_model" and v not in asr.MODELS) or (k == "generate_model" and v not in asr.GEN_MODELS) or \
           (k == "whisper_device" and v not in ("auto", "cpu", "cuda")) or \
           (k == "subtitle_language" and v not in languages.LANGS) or \
           (k in ("quiet_hours", "check_hours") and v and not re.match(r"^\d{1,2}-\d{1,2}$", v)):
            errors.append(k)
            continue
        settings.set(k, v)
    if int(settings.get("min_clips")) > int(settings.get("check_clips")):
        settings.set("min_clips", int(settings.get("check_clips")))
    if any(settings.get(k) != v for k, v in before.items()):
        engine.enqueue("full_scan")
    if errors:
        return JSONResponse({"ok": False, "errors": errors}, 400)
    return {"ok": True}


@app.post("/api/settings/credentials")
async def api_credentials(request: Request):
    data = await body(request)
    user, pw = str(data.get("username") or "").strip(), str(data.get("password") or "")
    if not user or len(pw) < 8:
        return JSONResponse({"error": "Username required and password must be at least 8 characters"}, 400)
    auth.create_user(user, pw)
    return {"ok": True}


@app.post("/api/settings/test/{app_name}")
async def api_test(request: Request, app_name: str):
    if app_name == "dubbarr":
        data = await body(request)
        url = str(data.get("url") or settings.get("dubbarr_url") or "")
        key = data.get("api_key")
        if not key or str(key).startswith("•"):
            key = settings.get("dubbarr_api_key")
        try:
            return {"ok": True, "version": peer.hello(url, key).get("version", "?")}
        except (RuntimeError, ValueError) as e:
            return JSONResponse({"ok": False, "error": str(e)}, 400)
    if app_name == "bazarr":
        data = await body(request)
        url = str(data.get("url") or settings.get("bazarr_url") or "")
        key = data.get("api_key")
        if not key or str(key).startswith("•"):
            key = settings.get("bazarr_api_key")
        try:
            st = bazarr.Bazarr(url, key).status() or {}
            return {"ok": True, "version": st.get("bazarr_version", "?")}
        except bazarr.BazarrError as e:
            return JSONResponse({"ok": False, "error": str(e)}, 400)
    if app_name not in ("sonarr", "radarr"):
        return JSONResponse({"error": "bad app"}, 400)
    data = await body(request)
    url = str(data.get("url") or settings.get(f"{app_name}_url") or "")
    key = data.get("api_key")
    if not key or str(key).startswith("•"):
        key = settings.get(f"{app_name}_api_key")
    try:
        st = arr.client(app_name, url, key).status() or {}
        return {"ok": True, "version": st.get("version", "?")}
    except arr.ArrError as e:
        return JSONResponse({"ok": False, "error": str(e)}, 400)


@app.post("/api/settings/test-notify")
async def api_test_notify(request: Request):
    ok = notify.send("digest", "Test notification", "If you can read this, Subarr notifications work.", force=True)
    return {"ok": ok}


@app.post("/api/settings/regenerate-key")
async def api_regen(request: Request):
    if settings.env_value("api_key"):
        return JSONResponse({"error": "API key is set by SUBARR_API_KEY"}, 400)
    import secrets as _s
    settings.set("api_key", _s.token_hex(16))
    return {"ok": True, "api_key": settings.get("api_key")}


@app.post("/api/diagnostics")
def api_diagnostics():
    import shutil
    out = []

    def add(name, ok, msg):
        out.append({"name": name, "ok": ok, "msg": msg})

    for tool in ("ffprobe", "ffmpeg"):
        path = shutil.which(tool)
        add(tool, bool(path), path or "not found in the container")
    if asr.available():
        add("GPU", True, "NVIDIA GPU found (CUDA)" if asr.cuda_ok() else "none found, using the CPU")
        ok, msg = asr.selftest()
        add("Whisper", ok, msg)
    else:
        add("Whisper", False, "not installed in this image")
    samples = db.q("SELECT title, path FROM items WHERE path IS NOT NULL ORDER BY RANDOM() LIMIT 50")
    checked = 0
    for it in samples:
        local = settings.map_path(it["path"])
        exists = os.path.isdir(local)
        add(f"Media path ({it['title']})", exists,
            f"Sonarr/Radarr path {it['path']} → in Subarr {local}: " + ("found" if exists else
            "NOT found. Mount your media at the same container path Sonarr uses, or add a path mapping."))
        if exists:
            add("Media access", os.access(local, os.W_OK),
                "read/write: Subarr can write subtitles" if os.access(local, os.W_OK) else
                "read-only: checking works, but fixing and generating need read/write")
        checked += 1
        if checked >= 3:
            break
    if not checked:
        add("Media path", False, "no library synced yet")
    return {"checks": out}


@app.post("/api/webhook/{app_name}")
async def webhook(request: Request, app_name: str):
    if app_name not in ("sonarr", "radarr"):
        return JSONResponse({"error": "bad app"}, 400)
    raw = await request.body()
    if len(raw) > 2_000_000:
        return JSONResponse({"error": "too large"}, 413)
    try:
        data = json.loads(raw or b"{}")
    except ValueError:
        return JSONResponse({"error": "bad json"}, 400)
    event = data.get("eventType", "")
    if event == "Test":
        db.log("info", f"{app_name.title()} webhook test received", "The connection works.")
        return {"ok": True}
    obj = data.get("series" if app_name == "sonarr" else "movie") or {}
    try:
        iid = int(obj.get("id"))
    except (TypeError, ValueError):
        return {"ok": True, "ignored": True}
    if event in ("Download", "Upgrade", "SeriesAdd", "MovieAdded", "Rename", "MovieFileDelete", "EpisodeFileDelete"):
        engine.enqueue("sync_item", app_name, iid)
    return {"ok": True}


POSTER_DIR = os.path.join(db.CONFIG_DIR, "cache", "posters")
PLACEHOLDER = ('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 170 250"><rect width="170" height="250" fill="#1a1d22"/>'
               '<rect x="45" y="150" width="80" height="10" rx="5" fill="#3a414c"/><rect x="60" y="168" width="50" '
               'height="10" rx="5" fill="#3a414c"/></svg>')


@app.get("/poster/{app_name}/{item_id}")
def poster(app_name: str, item_id: int):
    return _cover(app_name, item_id, "poster-500.jpg", "poster")


@app.get("/fanart/{app_name}/{item_id}")
def fanart(app_name: str, item_id: int):
    return _cover(app_name, item_id, "fanart.jpg", "fanart")


def _cover(app_name, item_id, remote, kind):
    """Covers come through Subarr so the Sonarr/Radarr API key never reaches the browser. Cached 7 days."""
    if app_name not in ("sonarr", "radarr"):
        return Response(PLACEHOLDER, media_type="image/svg+xml")
    path = os.path.join(POSTER_DIR, f"{app_name}-{item_id}-{kind}.jpg")
    if not (os.path.isfile(path) and time.time() - os.path.getmtime(path) < 7 * 86400):
        c = arr.client(app_name)
        try:
            import httpx
            r = httpx.get(f"{c.url}/api/v3/mediacover/{item_id}/{remote}", headers={"X-Api-Key": c.api_key},
                          timeout=30)
            if r.status_code == 200 and r.headers.get("content-type", "").startswith("image/") and len(r.content) < 15_000_000:
                os.makedirs(POSTER_DIR, exist_ok=True)
                with open(path + ".tmp", "wb") as fh:
                    fh.write(r.content)
                os.replace(path + ".tmp", path)
        except Exception:  # noqa: BLE001
            pass
    if os.path.isfile(path):
        with open(path, "rb") as fh:
            return Response(fh.read(), media_type="image/jpeg", headers={"Cache-Control": "private, max-age=86400"})
    if kind == "fanart":
        return Response(status_code=404)
    return Response(PLACEHOLDER, media_type="image/svg+xml", headers={"Cache-Control": "private, max-age=600"})


@app.get("/favicon.ico")
def favicon():
    return RedirectResponse("/static/logo.svg")
