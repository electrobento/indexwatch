import json, logging, os, re
from datetime import datetime, timedelta, timezone
from contextlib import asynccontextmanager
from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from markupsafe import Markup
import hashlib
import urllib.parse
import zoneinfo
from . import analysis, arr as arrmod, auth, config as cfg, db, demo, export, indexers, instances, lineup, prefs, settings, store, updates, worker
from .arr import Arr

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger("indexwatch")

class _HideSecrets(logging.Filter):
    """Radarr/Sonarr send the webhook token in the address, and uvicorn's access log prints the whole address. Mask it, so
    nobody leaks it by pasting their logs into a bug report."""
    _tok = re.compile(r"([?&]token=)[^&\s\"']+", re.I)
    def filter(self, record):
        def clean(v): return self._tok.sub(r"\1***", v) if isinstance(v, str) else v
        if isinstance(record.args, tuple):
            record.args = tuple(clean(a) for a in record.args)
        elif isinstance(record.args, dict):
            record.args = {k: clean(v) for k, v in record.args.items()}
        if isinstance(record.msg, str):
            record.msg = clean(record.msg)
        return True

for _name in ("uvicorn.access", "uvicorn.error", "httpx", "indexwatch"):
    logging.getLogger(_name).addFilter(_HideSecrets())
T = Jinja2Templates(directory=os.path.join(os.path.dirname(__file__), "templates"))
T.env.filters["local"] = store.local          # UTC string from the DB -> configured timezone
T.env.globals["tz_abbrev"] = store.tz_abbrev
STATIC_DIR = os.path.join(os.path.dirname(__file__), "static")

def _asset_version():
    h = hashlib.md5()
    for n in ("app.css", "app.js"):
        with open(os.path.join(STATIC_DIR, n), "rb") as f:
            h.update(f.read())
    return h.hexdigest()[:10]

T.env.globals["asset_v"] = _asset_version()      # changes when the stylesheet or script does, so browsers refetch

def icon(name, cls=""):
    """Inline SVG icon from the sprite in _icons.html. Nothing is fetched from anywhere."""
    c = f"ic ic-{name} {cls}".strip()
    return Markup(f'<svg class="{c}" aria-hidden="true" focusable="false"><use href="#i-{name}"/></svg>')

T.env.globals["icon"] = icon
T.env.globals["demo"] = cfg.DEMO
T.env.globals["update_notice"] = updates.notice
T.env.globals["version"] = cfg.display_version()
logging.Formatter.converter = staticmethod(lambda secs: datetime.fromtimestamp(secs, store.TZ).timetuple())  # local log times
CLIENTS = {}  # slot ("radarr", "radarr2", "sonarr3"...) -> Arr

def reload_clients(sync=True):
    """Make the running clients match the instances in the database, without a restart."""
    want = {i["slot"]: i for i in settings.instances()}
    for slot in list(CLIENTS):
        i, c = want.get(slot), CLIENTS[slot]
        if not i or i["url"] != c.url or i["key"] != c.key:
            CLIENTS.pop(slot, None)
            c.close()
    for slot, i in want.items():
        if slot not in CLIENTS:
            CLIENTS[slot] = Arr(i["app"], slot, i["url"], i["key"])
    if sync:
        worker.request_sync()

@asynccontextmanager
async def lifespan(app):
    if cfg.DEMO:
        # Sample data only: no environment import, no Radarr/Sonarr clients, no worker. See app/demo.py.
        demo.prepare()
        db.init()
        demo.seed()
        settings.apply()
        demo.start_reset()
        log.info("DEMO MODE: sample data only, read-only, no login, no outside connections")
        yield
        worker.stop.set()
        db.checkpoint()
        return
    db.init()
    note = settings.bootstrap_from_env()
    if note:
        log.info("first start: %s. From now on the settings in the database are used and the environment is ignored.", note)
    settings.apply()
    insts = settings.instances()
    reload_clients(sync=False)
    log.info("configured: %s", ", ".join(f"{i['slot']} ({i['name']})" for i in insts) or "no instances yet")
    if not auth.has_password():
        log.info("no dashboard password is set: open the dashboard in a browser to set one")
    worker.start(CLIENTS)
    updates.start()
    yield
    worker.stop.set(); worker.WAKE.set()
    updates.stop.set()
    db.checkpoint()

app = FastAPI(lifespan=lifespan, title="IndexWatch", docs_url=None, redoc_url=None, openapi_url=None)

class _Static(StaticFiles):
    async def get_response(self, path, scope):
        r = await super().get_response(path, scope)
        r.headers["Cache-Control"] = "public, max-age=86400"
        return r

app.mount("/static", _Static(directory=STATIC_DIR), name="static")

# ---- access control: everything needs the dashboard password except /health, the webhooks (own token) and the login pages
def _is_api(path):
    return path.startswith("/api/") or path.startswith("/export/")

DEMO_CSP = ("default-src 'self'; script-src 'self' 'unsafe-inline'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; "
            "font-src 'self'; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'")

async def _demo_gate(request: Request, call_next):
    """The public demo: look but don't touch. Only GET/HEAD get through, and the parts that only make sense on a real
    installation (webhooks, setup, login, the guide, exports) are closed."""
    path = request.url.path
    if path.startswith("/webhook/"):
        return JSONResponse({"error": "webhooks are turned off in the demo"}, status_code=404)
    if request.method not in ("GET", "HEAD"):
        if _is_api(path):
            return JSONResponse({"error": "read-only demo"}, status_code=403)
        r = T.TemplateResponse(request, "demo_blocked.html", {"bare": True}, status_code=403)
    elif path.startswith("/export/"):
        r = JSONResponse({"error": "exports are turned off in the demo"}, status_code=404)
    elif path in ("/setup", "/login", "/export", "/wizard") or path.startswith("/wizard/") or path.startswith("/indexers/"):
        r = RedirectResponse("/", status_code=303)
    else:
        r = await call_next(request)
    r.headers["Content-Security-Policy"] = DEMO_CSP
    r.headers["X-Content-Type-Options"] = "nosniff"
    r.headers["X-Frame-Options"] = "DENY"
    r.headers["Referrer-Policy"] = "no-referrer"
    return r

@app.middleware("http")
async def gate(request: Request, call_next):
    if cfg.DEMO:
        return await _demo_gate(request, call_next)
    path = request.url.path
    if path in ("/health", "/favicon.ico") or path.startswith("/webhook/") or path.startswith("/static/"):   # static files are the look of the page, nothing private
        return await call_next(request)
    if not auth.has_password():
        if path == "/setup":
            return await call_next(request)
        if _is_api(path):
            return JSONResponse({"error": "set a dashboard password first"}, status_code=401)
        return RedirectResponse("/setup", status_code=303)
    if path == "/setup":
        return RedirectResponse("/", status_code=303)
    if path == "/login" or auth.valid_session(request.cookies.get(auth.COOKIE, "")):
        return await call_next(request)
    if _is_api(path):
        return JSONResponse({"error": "login required"}, status_code=401)
    nxt = urllib.parse.quote(path + (("?" + request.url.query) if request.url.query else ""), safe="/")
    return RedirectResponse(f"/login?next={nxt}", status_code=303)

async def _form(request):
    body = (await request.body()).decode("utf-8", "replace")
    return {k: v[0] for k, v in urllib.parse.parse_qs(body, keep_blank_values=True).items()}

def _start_session(request, to="/"):
    r = RedirectResponse(to, status_code=303)
    secure = request.url.scheme == "https" or request.headers.get("x-forwarded-proto", "").lower() == "https"
    r.set_cookie(auth.COOKIE, auth.make_session(), max_age=auth.SESSION_DAYS * 86400, httponly=True, samesite="lax", secure=secure)
    return r

@app.get("/setup")
def setup_page(request: Request):
    return T.TemplateResponse(request, "setup.html", {"bare": True, "error": None})

@app.post("/setup")
async def setup_submit(request: Request):
    f = await _form(request)
    pw, again = f.get("password", ""), f.get("again", "")
    err = (f"The password must be at least {auth.MIN_LEN} characters." if len(pw) < auth.MIN_LEN
           else "The two entries do not match." if pw != again else None)
    if err:
        return T.TemplateResponse(request, "setup.html", {"bare": True, "error": err}, status_code=400)
    auth.set_password(pw)
    log.info("dashboard password set")
    return _start_session(request, "/wizard/stack")

@app.get("/login")
def login_page(request: Request, next: str = "/"):
    return T.TemplateResponse(request, "login.html", {"bare": True, "error": None, "next": auth.safe_next(next)})

@app.post("/login")
async def login_submit(request: Request):
    f = await _form(request)
    nxt = auth.safe_next(f.get("next", "/"))
    wait = auth.locked_for()
    if wait:
        return T.TemplateResponse(request, "login.html", {"bare": True, "next": nxt,
                                  "error": f"Too many wrong passwords. Try again in {wait} seconds."}, status_code=429)
    if auth.check_password(f.get("password", "")):
        auth.record_success()
        return _start_session(request, nxt)
    auth.record_failure()
    log.warning("failed dashboard login from %s", request.client.host if request.client else "?")
    return T.TemplateResponse(request, "login.html", {"bare": True, "next": nxt, "error": "Wrong password."}, status_code=401)

@app.post("/logout")
def logout():
    r = RedirectResponse("/login", status_code=303)
    r.delete_cookie(auth.COOKIE)
    return r

def _grab_from_webhook(src, inst, p):
    rel = p.get("release") or {}
    common = dict(source=src, instance=inst, download_id=p.get("downloadId"), release_title=rel.get("releaseTitle"),
                  indexer=rel.get("indexer"), size=rel.get("size"), quality=rel.get("quality"),
                  cf_score=rel.get("customFormatScore"), grabbed_at=store.iso(store.now()),
                  cf_names=store.cf_names(rel.get("customFormats") if isinstance(rel.get("customFormats"), list)
                                          else (p.get("customFormatInfo") or {}).get("customFormats")))
    if src == "radarr":
        m = p.get("movie") or {}
        if not m.get("id"):
            return None
        return {**common, "kind": "single", "media_id": m["id"], "media_title": f"{m.get('title')} ({m.get('year')})"}
    eps, s = p.get("episodes") or [], p.get("series") or {}
    if not eps or not eps[0].get("id"):
        return None
    if len(eps) > 1:
        t = f"{s.get('title')} S{(eps[0].get('seasonNumber') or 0):02d} pack ({len(eps)} episodes)"
        return {**common, "kind": "pack", "media_id": eps[0]["id"], "media_title": t}
    return {**common, "kind": "single", "media_id": eps[0]["id"],
            "media_title": f"{s.get('title')} {store.ep_label(eps[0])}"}

@app.get("/favicon.ico", include_in_schema=False)
def favicon():
    return FileResponse(os.path.join(STATIC_DIR, "favicon.ico"), media_type="image/x-icon", headers={"Cache-Control": "public, max-age=86400"})

@app.get("/health")
def health():
    """For Docker's health check and monitoring. Open without a login, so it says nothing about instances or indexers.
    Answers 503 when the database cannot be read or the background worker has stopped (Docker then marks the container
    unhealthy)."""
    try:
        db.row("SELECT count(*) n FROM settings")
        database = "ok"
    except Exception:
        database = "error"
    if cfg.DEMO:
        w = "off"                      # the demo never syncs or searches
    elif worker.alive():
        w = "running"
    elif worker.THREAD is None or worker.stop.is_set():
        w = "stopped"                  # not started yet, or shutting down
    else:
        w = "dead"
    errors = sum(1 for st in worker.STATUS.values() if not st.get("ok"))
    ok = database == "ok" and w != "dead"
    body = {"ok": ok, "database": database, "worker": w, "last_sync": worker.LAST_SYNC, "instances_failing": errors}
    return JSONResponse(body, status_code=200 if ok else 503)

def _auth(token):
    if cfg.WEBHOOK_TOKEN and token != cfg.WEBHOOK_TOKEN:
        raise HTTPException(401, "bad token")

def _norm(s):
    return re.sub(r"[^a-z0-9]+", "-", (s or "").lower()).strip("-")

def _slot_for(app_name, label):
    """/webhook/radarr2 uses the slot. The older /webhook/<app>/<name> form still works: it matches the slot or the display name."""
    c = CLIENTS.get(label)
    if c and c.app == app_name:
        return label
    for i in settings.instances():
        if i["app"] == app_name and _norm(i["name"]) == _norm(label):
            return i["slot"]
    return None

async def _handle(slot, request):
    c = CLIENTS.get(slot)
    if not c:
        raise HTTPException(404, f"no configured instance '{slot}' (configured: {', '.join(sorted(CLIENTS)) or 'none'})")
    p = await request.json()
    settings.put("wh_seen_" + slot, store.iso(store.now()))
    if p.get("eventType") == "Grab":
        g = _grab_from_webhook(c.app, c.name, p)
        if g:
            gid, gat, created = store.upsert_grab(g)
            store.ensure_probes(gid, gat, g["kind"], created)
    return {"ok": True}

# /webhook/radarr, /webhook/radarr2 ... /webhook/sonarr4 : one URL per slot, unaffected by display-name changes
@app.post("/webhook/{slot}")
async def webhook_slot(slot: str, request: Request, token: str = ""):
    _auth(token)
    return await _handle(slot, request)

# older form: /webhook/radarr/ClientB
@app.post("/webhook/{app_name}/{label}")
async def webhook_named(app_name: str, label: str, request: Request, token: str = ""):
    _auth(token)
    slot = _slot_for(app_name, label)
    if not slot:
        raise HTTPException(404, f"no configured {app_name} instance matching '{label}'")
    return await _handle(slot, request)

# ---- instances page
FLASH = {"added": "Added {name}. Its recent history is being read now.", "saved": "Saved {name}.", "enabled": "{name} is enabled.",
         "disabled": "{name} is disabled. Its history is kept and checks due meanwhile wait for it to come back.",
         "removed": "Removed {name}. Its history stays, under that name.",
         "sync": "Syncing {name} now. Reload the page in a moment to see the result."}
FLASH_ALL = {"syncall": "Syncing all instances now. Reload the page in a moment to see the results."}

def _inst_page(request, status=200, **extra):
    base = settings.get("public_url") or str(request.base_url).rstrip("/")
    ctx = {"instances": [{**i, "status": worker.STATUS.get(i["slot"]), "syncing": worker.pending(i["slot"]), "can_sync": i["slot"] in CLIENTS}
                         for i in instances.all_view()], "any_sync": bool(CLIENTS),
           "token": cfg.WEBHOOK_TOKEN, "base": base, "base_saved": bool(settings.get("public_url")), "error": None, "form": {}, "form_for": None, "test": None,
           "test_for": None, "flash": None, "allow_anyway": False}
    ctx.update(extra)
    return T.TemplateResponse(request, "instances.html", ctx, status_code=status)

def _done(code, slot):
    return RedirectResponse(f"/instances?done={code}&slot={urllib.parse.quote(slot)}", status_code=303)

@app.get("/instances")
def instances_page(request: Request, done: str = "", slot: str = ""):
    row = db.row("SELECT name FROM instances WHERE slot=?", (slot,)) if slot else None
    flash = FLASH[done].format(name="\u201c" + row["name"] + "\u201d") if done in FLASH and row else FLASH_ALL.get(done)
    return _inst_page(request, flash=flash)

async def _save(request, slot=None):
    f = await _form(request)
    wiz = f.get("wizard") == "1"      # added from the setup guide: stay in the guide
    def page(status=200, **kw):
        r = _wizard_page(request, "connect", status, **kw) if wiz else _inst_page(request, status, **kw)
        if f.get("api_key"):
            r.headers["Cache-Control"] = "no-store"     # the page hands the key the person just typed back to them
        return r
    action = f.get("action", "save")
    v, err = instances.validate(f.get("app", ""), f.get("name", ""), f.get("url", ""), f.get("api_key", ""), slot)
    which = slot or "add"
    if err:
        return page(400, error=err, form=f, form_for=which)
    days = None
    if wiz and f.get("backfill_days") is not None:     # the setup guide also asks how much history to read
        bclean, berr = settings.validate({**settings.current(), "backfill_days": f.get("backfill_days", "")})
        if "backfill_days" in berr:
            return page(400, error=berr["backfill_days"], form=f, form_for=which)
        days = bclean["backfill_days"]
    res = arrmod.test_connection(v["app"], v["url"], v["key"])
    if action == "test":
        return page(form=f, form_for=which, test=res, test_for=which)
    if not res["ok"] and action != "save_anyway":
        return page(400, error="Could not save yet: " + res["message"], form=f, form_for=which, allow_anyway=True)
    if days is not None and not slot:
        settings.save({"backfill_days": days})        # before the instance exists, so its first read uses it
    if slot:
        instances.update(slot, v)
        new = slot
    else:
        new = instances.add(v)
    reload_clients()
    log.info("instance %s %s", new, "updated" if slot else "added")
    if wiz:
        return RedirectResponse(f"/wizard/connect?added={urllib.parse.quote(new)}", status_code=303)
    return _done("saved" if slot else "added", new)

@app.post("/instances/add")
async def instances_add(request: Request):
    return await _save(request)

@app.post("/instances/{slot}/edit")
async def instances_edit(request: Request, slot: str):
    if not db.row("SELECT 1 FROM instances WHERE slot=? AND removed=0", (slot,)):
        raise HTTPException(404)
    return await _save(request, slot)

@app.post("/instances/{slot}/test")
def instances_test(request: Request, slot: str):
    r = db.row("SELECT * FROM instances WHERE slot=? AND removed=0", (slot,))
    if not r:
        raise HTTPException(404)
    return _inst_page(request, test=arrmod.test_connection(r["app"], r["url"], r["api_key"]), test_for=slot)

@app.post("/instances/{slot}/toggle")
def instances_toggle(slot: str):
    r = db.row("SELECT enabled FROM instances WHERE slot=? AND removed=0", (slot,))
    if not r:
        raise HTTPException(404)
    instances.set_enabled(slot, not r["enabled"])
    reload_clients()
    return _done("disabled" if r["enabled"] else "enabled", slot)

@app.post("/instances/sync")
async def instances_sync(request: Request):
    """Sync now: one instance (slot in the form) or all of them. Reads history and the indexer list only."""
    f = await _form(request)
    slot = f.get("slot", "")
    if slot and slot not in CLIENTS:
        raise HTTPException(404)
    worker.request_sync(slot or None, wake=True)
    log.info("sync requested from the Instances page: %s", slot or "all instances")
    return RedirectResponse(f"/instances?done=sync&slot={urllib.parse.quote(slot)}" if slot else "/instances?done=syncall", status_code=303)

@app.post("/instances/{slot}/remove")
def instances_remove(slot: str):
    if not db.row("SELECT 1 FROM instances WHERE slot=? AND removed=0", (slot,)):
        raise HTTPException(404)
    instances.remove(slot)
    reload_clients()
    log.info("instance %s removed", slot)
    return _done("removed", slot)

# ---- first-start setup guide (every step can be skipped; it can be reopened from Settings)
WIZARD_STEPS = ("stack", "connect", "webhooks", "timezone", "done")   # step 1 is the password page (/setup)

def _wizard_page(request, step, status=200, **extra):
    base = settings.get("public_url") or str(request.base_url).rstrip("/")
    insts = []
    for i in instances.all_view():
        seen = settings.get("wh_seen_" + i["slot"])
        insts.append({**i, "status": worker.STATUS.get(i["slot"]), "seen": seen,
                      "hook": f"{base}/webhook/{i['slot']}" + (f"?token={urllib.parse.quote(cfg.WEBHOOK_TOKEN)}" if cfg.WEBHOOK_TOKEN else "")})
    ctx = {"bare": True, "step": step, "n": WIZARD_STEPS.index(step) + 2, "total": len(WIZARD_STEPS) + 1, "instances": insts,
           "base": base, "base_saved": bool(settings.get("public_url")), "v": settings.current(), "zones": sorted(zoneinfo.available_timezones()),
           "tz_now": store.tz_abbrev(), "defaults": settings.defaults(), "error": None, "errors": {}, "form": {}, "form_for": None,
           "test": None, "test_for": None, "allow_anyway": False, "flash": None, "tz_saved": settings.get("tz_chosen") == "1"}
    added = request.query_params.get("added")
    if added:
        row = db.row("SELECT name FROM instances WHERE slot=?", (added,))
        if row:
            ctx["flash"] = f"Added \u201c{row['name']}\u201d. Its recent history is being read now."
    ctx.update(extra)
    return T.TemplateResponse(request, "wizard.html", ctx, status_code=status)

@app.get("/wizard")
def wizard_start():
    return RedirectResponse("/wizard/stack", status_code=303)

@app.get("/wizard/status.json")
def wizard_status():
    out = {}
    for i in instances.all_view():
        seen = settings.get("wh_seen_" + i["slot"])
        out[i["slot"]] = {"seen": seen, "local": (store.local(seen) + " " + store.tz_abbrev()) if seen else None}
    return out

@app.get("/wizard/{step}")
def wizard_step(request: Request, step: str):
    if step not in WIZARD_STEPS:
        raise HTTPException(404)
    return _wizard_page(request, step)

@app.post("/wizard/webhooks")
async def wizard_webhooks(request: Request):
    f = await _form(request)
    clean, errors = settings.validate({**settings.current(), "public_url": f.get("public_url", "")})
    errors = {k: v for k, v in errors.items() if k == "public_url"}
    if errors:
        return _wizard_page(request, "webhooks", 400, errors=errors, v={**settings.current(), "public_url": f.get("public_url", "")})
    settings.save({"public_url": clean["public_url"]})
    return RedirectResponse("/wizard/webhooks?saved=1", status_code=303)

@app.post("/wizard/timezone")
async def wizard_timezone(request: Request):
    f = await _form(request)
    clean, errors = settings.validate({**settings.current(), "tz": f.get("tz", "")})
    errors = {k: v for k, v in errors.items() if k == "tz"}
    if errors:
        return _wizard_page(request, "timezone", 400, errors=errors, v={**settings.current(), "tz": f.get("tz", "")})
    settings.save({"tz": clean["tz"]})
    settings.put("tz_chosen", "1")
    return RedirectResponse("/wizard/done", status_code=303)

# ---- settings page
SETTINGS_FLASH = {"saved": "Settings saved. They are already in effect.", "defaults": "The tuning settings were put back to their defaults.",
                  "token": "A new webhook token was created. Update the webhook address in every Radarr and Sonarr (copy it from the Instances page)."}

def _update_status():
    u = updates.status()
    u["checked_str"] = (store.local(store.iso(datetime.fromtimestamp(u["checked_at"], timezone.utc))) + " " + store.tz_abbrev()) if u["checked_at"] else ""
    return u

def _ix_rows(form=None):
    """One row per indexer for the per-indexer Settings lists, with what is stored (or what was just typed, after an error)."""
    stored, used, act = prefs.all_prefs(), lineup.limit_usage(), ({} if cfg.DEMO else indexers.activity())
    out = []
    for i, n in enumerate(prefs.names()):
        p = stored.get(n) or {}
        def num(v):
            return "" if v is None else ("%g" % v)
        row = {"i": i, "name": n, "paid": num(p.get("paid")), "months": num(p.get("months")), "life": bool(p.get("lifetime")),
               "ends": p.get("ends") or "", "limit": "" if p.get("daily_limit") is None else str(p["daily_limit"]),
               "used": used.get(n, 0), "state": (act.get(n) or {}).get("state", "active")}
        if form is not None:
            j = next((k[5:] for k, v in form.items() if k.startswith("name_") and v == n), None)
            if j is not None:
                row.update(paid=form.get(f"paid_{j}", row["paid"]), months=form.get(f"months_{j}", row["months"]),
                           life=form.get(f"life_{j}", "") in ("1", "on"), ends=form.get(f"ends_{j}", row["ends"]),
                           limit=form.get(f"limit_{j}", row["limit"]), i=j)
        out.append(row)
    return out

def _settings_page(request, status=200, **extra):
    ctx = {"v": settings.current(), "errors": {}, "flash": None, "need_confirm": False, "start": "", "defaults_confirm": False, "defaults_error": None, "token": cfg.WEBHOOK_TOKEN,
           "zones": sorted(zoneinfo.available_timezones()), "tz_now": store.tz_abbrev(), "defaults": settings.defaults(),
           "upd": _update_status(), "ix_rows": _ix_rows(extra.pop("ix_form", None)), "pricing_on": prefs.pricing_on(), "currency": prefs.currency()}
    ctx.update(extra)
    return T.TemplateResponse(request, "settings.html", ctx, status_code=status)

@app.get("/settings")
def settings_page(request: Request, done: str = ""):
    return _settings_page(request, flash=SETTINGS_FLASH.get(done))

# Each section of the Settings page is its own form and saves on its own. A post without a section (older callers) saves everything it carries.
SETTINGS_SECTIONS = {"checks": ("early_check", "final_check", "min_sample", "min_decisive"), "syncing": ("sync_minutes", "backfill_days"), "display": ("tz", "time_format", "start_page"), "updates": ("update_check",),
                     "rejections": ("ignorable_rejections",), "webhooks": ("public_url",)}
SETTINGS_FIELDS = ("early_check", "final_check", "sync_minutes", "backfill_days", "min_sample", "min_decisive", "ignorable_rejections", "tz", "public_url")

STORED_AS = {"early_check": "probe_offsets", "final_check": "probe_offsets"}
KEEP_IF_ABSENT = ("min_decisive", "time_format", "start_page")       # newer fields: a post without them (an older page or script) keeps the stored value     # form field -> the setting it is stored in

@app.post("/settings")
async def settings_save(request: Request):
    f = await _form(request)
    sec = f.get("section", "")
    fields = SETTINGS_SECTIONS.get(sec)
    if fields:   # only this section's values change; everything else keeps what is stored
        clean, errors = settings.validate({**settings.current(), **{k: f.get(k, "") for k in fields if k in f or k not in KEEP_IF_ABSENT}})
        errors = {k: v for k, v in errors.items() if k in fields}
        clean = {STORED_AS.get(k, k): clean[STORED_AS.get(k, k)] for k in fields if STORED_AS.get(k, k) in clean}
    else:
        clean, errors = settings.validate(f)
    shown = {**settings.current(), **{k: f.get(k, "") for k in (fields or SETTINGS_FIELDS) if k in f or k not in KEEP_IF_ABSENT}}
    allview = f.get("view") == "all"      # saved from the "All settings" view: stay there
    start = "all" if allview else (sec if fields else "")
    if errors:
        return _settings_page(request, 400, v=shown, errors=errors, start=start)
    if "probe_offsets" in clean and clean["probe_offsets"] != settings.norm_offsets(settings.get("probe_offsets")) and not f.get("confirm_offsets"):
        return _settings_page(request, 400, v=shown, need_confirm=True, start=start or "checks",
                              errors={"probe_offsets": "Changing the check times only affects new grabs. Tick the box below to confirm."})
    settings.save(clean)
    log.info("settings saved%s", f" ({sec})" if fields else "")
    return RedirectResponse("/settings?done=saved" + ("#all" if allview else f"#{sec}" if fields else ""), status_code=303)

@app.post("/settings/defaults")
async def settings_defaults(request: Request):
    f = await _form(request)
    clean, errors = settings.validate({**settings.current(), **settings.defaults()})
    if clean["probe_offsets"] != settings.norm_offsets(settings.get("probe_offsets")) and not f.get("confirm_offsets"):
        return _settings_page(request, 400, start="all" if f.get("view") == "all" else "defaults", defaults_confirm=True,
                              defaults_error="Putting the defaults back would change the check times, which only affects new grabs. "
                                             "Tick the box next to Restore defaults to confirm.")
    settings.save({k: clean[k] for k in settings.TUNING})
    return RedirectResponse("/settings?done=defaults#" + ("all" if f.get("view") == "all" else "defaults"), status_code=303)

@app.post("/settings/pricing")
async def settings_pricing(request: Request):
    """Settings, Pricing: the on/off switch and what each indexer cost. Turning it off keeps the prices."""
    f = await _form(request)
    clean, errors = prefs.parse_prices(f)
    if errors:
        return _settings_page(request, 400, errors=errors, start="pricing", ix_form=f)
    settings.put("pricing_on", "1" if f.get("pricing_on") in ("1", "on") else "0")
    settings.put("currency", (f.get("currency") or "").strip() or "$")
    for r in clean:
        prefs.save_price(r["name"], r["paid"], r["months"], r["lifetime"], r["ends"])
    log.info("pricing settings saved")
    return RedirectResponse("/settings?done=saved#" + ("all" if f.get("view") == "all" else "pricing"), status_code=303)

@app.post("/settings/limits")
async def settings_limits(request: Request):
    """Settings, Experimental, Check limits: how many checks a day each indexer may be searched by. Empty is no limit."""
    f = await _form(request)
    clean, errors = prefs.parse_limits(f)
    if errors:
        return _settings_page(request, 400, errors=errors, start="experimental", ix_form=f)
    for r in clean:
        prefs.save_limit(r["name"], r["daily_limit"])
    log.info("check limits saved")
    return RedirectResponse("/settings?done=saved#" + ("all" if f.get("view") == "all" else "experimental"), status_code=303)

@app.post("/settings/update-check")
def settings_update_check(request: Request):
    updates.check()              # does nothing unless update checks are on; the result is shown on the Settings page
    return RedirectResponse("/settings#updates", status_code=303)

@app.post("/settings/token")
async def settings_token(request: Request):
    f = await _form(request)
    settings.regenerate_token()
    log.info("webhook token regenerated")
    return RedirectResponse("/settings?done=token#" + ("all" if f.get("view") == "all" else "token"), status_code=303)

EXPORT_FILES = {"grabs.csv": "text/csv", "candidates.csv": "text/csv", "indexers.csv": "text/csv",
                "dictionary.txt": "text/plain", "all.zip": "application/zip"}

def _filters(days, source, instance):
    return dict(days=max(1, min(days, 3650)), source=source if source in ("radarr", "sonarr") else "all",
                instance=instance)

# The Indexers and Redundancy pages share their window, app and instance filters, remembered per browser in a cookie:
# what you picked last stays picked as you move around. Values in the address always win (and become the remembered ones).
VIEW_COOKIE = "iw_view"
ALL_TIME = 3650                              # "All time" in the window menus (and the export page): ten years
WINDOWS = (7, 30, 90, 180, 365, ALL_TIME)    # the choices in the window menus
VIEW_DEFAULT = "view_default"                # Settings key: the filters saved with "Save as default" ("days|source|instance")

def _parse_view(value):
    """'days|source|instance' -> dict with the parts that are valid (a window that is not on the menus is dropped)."""
    try:
        d, s, i = (value or "").split("|", 2)
        out = {"days": int(d), "source": s, "instance": urllib.parse.unquote(i)}
    except ValueError:
        return {}
    if out["days"] not in WINDOWS:
        out.pop("days")
    return out

def _view_value(f):
    return f"{f['days']}|{f['source']}|{urllib.parse.quote(f['instance'], safe='')}"

def view_default():
    """The default Apps/Client/Window of the Indexers and Redundancy pages: the saved one, otherwise 90 days, all apps and clients."""
    d = _parse_view(settings.get(VIEW_DEFAULT, ""))
    return _filters(d.get("days", 90), d.get("source", "all"), (d.get("instance") or "all")[:200])

def _view(request, days, source, instance):
    """(filters, changed): the filters to use, and whether the address set any of them (so the cookie gets updated)."""
    saved, dflt = _parse_view(request.cookies.get(VIEW_COOKIE, "")), view_default()
    changed = days is not None or source is not None or instance is not None
    f = _filters(days if days is not None else saved.get("days", dflt["days"]), source if source is not None else saved.get("source", dflt["source"]),
                 (instance if instance is not None else saved.get("instance", dflt["instance"]))[:200] or "all")
    return f, changed

def _view_ctx(f, page, extra=()):
    """What the Save as default / Reset icons need: whether the filters differ from the default, and the address of the default."""
    d = view_default()
    q = [("days", d["days"]), ("source", d["source"]), ("instance", d["instance"])] + list(extra)
    return {"vdef": d, "at_default": all(f[k] == d[k] for k in ("days", "source", "instance")),
            "reset_url": page + "?" + urllib.parse.urlencode(q), "here": page}

def window_label(days):
    return "all time" if days >= ALL_TIME else f"last {days} days"

T.env.globals["window_label"] = window_label
T.env.globals["WINDOWS"] = WINDOWS

@app.post("/view/default")
async def view_default_save(request: Request):
    """Save as default: the Apps/Client/Window shown on the Indexers and Redundancy pages are the new defaults."""
    f = await _form(request)
    try:
        days = int(f.get("days", ""))
    except ValueError:
        days = 0
    if days in WINDOWS:
        v = _filters(days, f.get("source", "all"), (f.get("instance") or "all")[:200])
        settings.put(VIEW_DEFAULT, _view_value(v))
        log.info("default filters saved: %s", window_label(v["days"]))
    back = f.get("back", "")
    back = back if isinstance(back, str) and back.split("?")[0] in ("/", "/indexers", "/redundancy") else "/indexers"
    return RedirectResponse(back, status_code=303)

def _remember_view(request, response, f):
    secure = request.url.scheme == "https" or request.headers.get("x-forwarded-proto", "").lower() == "https"
    response.set_cookie(VIEW_COOKIE, _view_value(f), max_age=365 * 86400, httponly=True, samesite="lax", secure=secure)
    return response

@app.get("/export")
def export_page(request: Request, days: int = 90, source: str = "all", instance: str = "all", names: str = ""):
    clients = store.client_names()
    f = _filters(days, source, instance)
    n = len(analysis.select_grabs(**f))
    return T.TemplateResponse(request, "export.html", {**f, "names": clients, "n_grabs": n, "with_names": names == "1"})

@app.get("/export/{name}")
def export_file(name: str, days: int = 90, source: str = "all", instance: str = "all", names: str = ""):
    if name not in EXPORT_FILES:
        raise HTTPException(404)
    with_names = names == "1"       # chosen for this download only; never stored
    files = export.build_all(**_filters(days, source, instance), with_names=with_names)
    stamp = store.now().astimezone(store.TZ).strftime("%Y%m%d") + ("-with-names" if with_names else "")
    body = export.build_zip(files) if name == "all.zip" else files[name].encode("utf-8")
    return Response(body, media_type=EXPORT_FILES[name],
                    headers={"Content-Disposition": f'attachment; filename="indexwatch-{stamp}-{name}"'})

@app.get("/redundancy")
def redundancy_page(request: Request, days: int | None = None, source: str | None = None, instance: str | None = None,
                    drop: list[str] = Query(default=[]), page: int = 1):
    f, changed = _view(request, days, source, instance)
    r = analysis.redundancy(drop=drop, kept=prefs.lifetime_names(), **f)
    per, rows, pages = 25, [], 1
    if r["custom"]:
        allg = r["custom"]["grabs"]
        pages = max(1, -(-len(allg) // per))
        page = min(max(page, 1), pages)
        rows = allg[(page - 1) * per: page * per]
    def purl(n):
        q = [("days", f["days"]), ("source", f["source"]), ("instance", f["instance"])] + [("drop", d) for d in drop] + [("page", n)]
        return "/redundancy?" + urllib.parse.urlencode(q) + "#affected"
    resp = T.TemplateResponse(request, "redundancy.html", {**f, "names": store.client_names(), "r": r, "page": page, "pages": pages,
                                                           "rows": rows, "per": per, "purl": purl,
                                                           **_view_ctx(f, "/redundancy", [("drop", d) for d in drop])})
    return _remember_view(request, resp, f) if changed else resp

@app.get("/api/redundancy.json")
def redundancy_json(days: int = 90, source: str = "all", instance: str = "all", drop: list[str] = Query(default=[])):
    r = analysis.redundancy(drop=drop, kept=prefs.lifetime_names(), **_filters(days, source, instance))
    if r["custom"]:       # machine-readable output stays anonymous, like the exports: no titles, release names or ids
        strip = lambda x: x and {"quality": x["quality"], "score": x["score"], "indexers": x["indexers"]}
        r["custom"]["grabs"] = [{"kind": g["kind"], "best": strip(g["best"]), "instead": strip(g["instead"])} for g in r["custom"]["grabs"]]
    return r

@app.get("/api/report.json")
def report_json(days: int = 90, source: str = "all", instance: str = "all"):
    return analysis.build_report(days, source, instance)

@app.get("/")
@app.get("/indexers")
def index(request: Request, days: int | None = None, source: str | None = None, instance: str | None = None, merged: str = "", to: str = "",
          g: int = 0, k: int = 0, show: str = ""):
    # "/" opens the start page chosen in Settings, Display. A "/" link with filters (?days=..., after a merge) is the Indexers page.
    start = settings.get("start_page", "indexers")
    if request.url.path == "/" and not request.query_params and start in settings.START_PAGES and start != "indexers":
        return RedirectResponse(settings.START_PAGES[start], status_code=302)
    f, changed = _view(request, days, source, instance)
    days, source, instance = f["days"], f["source"], f["instance"]
    names = store.client_names()
    flash = None
    if merged and to and not cfg.DEMO:         # shown once, after a merge
        flash = f"Merged “{merged}” into “{to}”: {g} grab{'' if g == 1 else 's'} and {k} check result{'' if k == 1 else 's'} moved."
    report = analysis.build_report(days, source, instance)
    act = {} if cfg.DEMO else indexers.activity()
    for i in report["indexers"]:
        i["state"] = (act.get(i["indexer"]) or {}).get("state", "active")
        i["hidden"] = bool((act.get(i["indexer"]) or {}).get("hidden"))
        i["confirmed"] = bool((act.get(i["indexer"]) or {}).get("confirmed"))
    pricing = prefs.pricing_on()
    cost_days = days
    if pricing:
        stored = prefs.all_prefs()
        cost_days = _cost_days(days, source, instance)
        for i in report["indexers"]:
            p = stored.get(i["indexer"])
            i["cost"] = prefs.cost(p, cost_days, i.get("decisive_final", 0))
            i["lifetime"] = bool(p and p.get("lifetime"))
    show_all = show == "inactive"
    n_hidden = sum(1 for i in report["indexers"] if i["hidden"])
    rows = report["indexers"] if show_all else [i for i in report["indexers"] if not i["hidden"]]
    base = {"days": days, "source": source, "instance": instance}
    link = lambda extra: "/?" + urllib.parse.urlencode({**base, **extra})
    resp = T.TemplateResponse(request, "index.html", {"r": report, "rows": rows, "n_hidden": n_hidden, "show_all": show_all,
                                                      "show_url": link({"show": "inactive"}), "hide_url": link({}), "days": days,
                                                      "source": source, "instance": instance, "names": names,
                                                      "n_instances": len(settings.instances()) if cfg.DEMO else len(CLIENTS),
                                                      "hints": [] if cfg.DEMO else indexers.open_hints(), "flash": flash,
                                                      "pricing": pricing, "money": prefs.money, "currency": prefs.currency(),
                                                      "cost_days": cost_days, **_view_ctx(f, "/indexers")})
    return _remember_view(request, resp, f) if changed else resp

def _cost_days(days, source, instance):
    """The days the cost column spreads a subscription over. "All time" would mean ten years of fees, so it uses the time
    since the first grab in view instead (at least one day)."""
    if days < ALL_TIME:
        return days
    first = min((g["grabbed_at"] for g in analysis.select_grabs(days, source, instance)), default=None)
    if not first:
        return 1
    return max(1, -(-int((store.now() - store.parse(first)).total_seconds()) // 86400))

# ---- merging indexers (the owner decides; nothing merges on its own)
# Step 1 picks the two names; step 2 shows what will move and asks for the confirmation. A link with both names filled in
# (the rename hint's) goes straight to step 2.
def _merge_page(request, step, status=200, **extra):
    ctx = {"step": step, "old": "", "to": "", "error": None, "options": indexers.options(), "aliases": indexers.aliases()}
    ctx.update(extra)
    if step == "confirm":
        ctx["counts"] = indexers.counts(ctx["old"])
    return T.TemplateResponse(request, "merge.html", ctx, status_code=status)

@app.get("/indexers/merge")
def merge_page(request: Request, old: str = "", to: str = "", back: str = ""):
    if back or not old or not to:       # step 1, with whatever was chosen so far
        return _merge_page(request, "pick", old=old, to=to)
    err = indexers.check_merge(old, to)
    if err:
        return _merge_page(request, "pick", 400, old=old, to=to, error=err)
    return _merge_page(request, "confirm", old=old, to=to)

@app.post("/indexers/merge")
async def merge_submit(request: Request):
    f = await _form(request)
    old, new = f.get("old", ""), f.get("to", "")
    err = indexers.check_merge(old, new)
    if err:
        return _merge_page(request, "pick", 400, old=old, to=new, error=err)
    if not f.get("confirm"):
        return _merge_page(request, "confirm", 400, old=old, to=new, error="Tick the box to confirm the merge.")
    n = indexers.merge(old, new)
    q = urllib.parse.urlencode({"merged": old, "to": new, "g": n["grabs"], "k": n["candidates"]})
    return RedirectResponse("/?" + q, status_code=303)

@app.post("/indexers/hint/dismiss")
async def hint_dismiss(request: Request):
    f = await _form(request)
    if (f.get("id") or "").isdigit():
        indexers.dismiss_hint(int(f["id"]))
    return RedirectResponse("/indexers", status_code=303)

def _ix_back(u):
    """Return to the Indexers page view the button was on (only a link of that page, never another site)."""
    return u if isinstance(u, str) and (u.startswith("/?") or u.startswith("/indexers")) else "/indexers"

@app.post("/indexers/confirm-removal")
async def confirm_removal(request: Request):
    """Removed or disabled on purpose: settle its checks now instead of after the grace days. Nothing is deleted."""
    f = await _form(request)
    indexers.confirm_removal(f.get("name", ""))
    return RedirectResponse(_ix_back(f.get("back")), status_code=303)

@app.post("/indexers/undo-removal")
async def undo_removal(request: Request):
    f = await _form(request)
    indexers.undo_removal(f.get("name", ""))
    return RedirectResponse(_ix_back(f.get("back")), status_code=303)

@app.post("/indexers/alias/forget")
async def alias_forget(request: Request):
    f = await _form(request)
    indexers.forget_alias(f.get("old", ""))
    return RedirectResponse("/indexers/merge#merged-names", status_code=303)

GRAB_SORTS = {"when": "g.grabbed_at", "title": "g.media_title COLLATE NOCASE", "indexer": "g.indexer COLLATE NOCASE",
              "score": "g.cf_score", "outcome": "g.outcome"}
GRAB_OUTCOMES = ("imported", "failed", "pending", "ignored", "removed")
GRAB_COUNTED = {"": "All grabs", "counted": "Counted in statistics", "excluded": "Excluded from statistics"}
GRAB_FLAGS = {"": "Any", "scheduled": "Check still to run", "incomplete": "Flagged incomplete", "reviewed": "Incomplete, reviewed",
              "waiting": "Waiting to settle"}
GRAB_PAGE_SIZES = (50, 100, 250)

def _local_day_utc(day, plus=0):
    """'2026-11-29' in the display timezone -> the UTC timestamp where that day starts (plus N days). None if not a date."""
    try:
        d = datetime.strptime(day, "%Y-%m-%d") + timedelta(days=plus)
    except ValueError:
        return None
    return store.iso(d.replace(tzinfo=store.TZ).astimezone(timezone.utc))

@app.get("/grabs")
def grabs(request: Request):
    qp = request.query_params
    q = (qp.get("q") or "").strip()[:200]
    outcome = qp.get("outcome", "all") if qp.get("outcome") in GRAB_OUTCOMES else "all"
    indexer, inst = (qp.get("indexer") or "")[:200], (qp.get("instance") or "")[:100]
    counted = qp.get("counted", "") if qp.get("counted") in ("counted", "excluded") else ""
    flag = qp.get("checks", "") if qp.get("checks") in GRAB_FLAGS else ""
    d_from = qp.get("from", "") if _local_day_utc(qp.get("from", "")) else ""
    d_to = qp.get("to", "") if _local_day_utc(qp.get("to", "")) else ""
    sort = qp.get("sort") if qp.get("sort") in GRAB_SORTS else "when"
    desc = qp.get("dir") != "asc"
    try:
        per = int(qp.get("per", 50))
    except ValueError:
        per = 50
    per = per if per in GRAB_PAGE_SIZES else 50
    try:
        page = max(1, int(qp.get("page", 1)))
    except ValueError:
        page = 1
    # scope: the window of the Indexers page, and optionally the grabs behind one of its counts (links from that page)
    try:
        s_days = int(qp.get("days", 0))
    except ValueError:
        s_days = 0
    s_days = s_days if 1 <= s_days <= 3650 else 0
    s_src = qp.get("source", "") if qp.get("source") in ("radarr", "sonarr") else ""
    s_client = (qp.get("client") or "")[:100]
    s_credit = qp.get("credit", "") if qp.get("credit") in analysis.CREDITS else ""
    s_by = (qp.get("by") or "")[:200] if s_credit else ""
    if s_credit and not s_by:
        s_credit = ""
    where, args = [], []
    if s_credit:
        ids = analysis.credited_ids(s_days or 90, s_src or "all", s_client or "all", s_credit, s_by)
        where.append("g.id IN (SELECT value FROM json_each(?))"); args.append(json.dumps(ids))
    elif s_days or s_src or s_client:
        if s_days: where.append("g.grabbed_at>=?"); args.append(store.iso(store.now() - timedelta(days=s_days)))
        if s_src: where.append("g.source=?"); args.append(s_src)
        if s_client:
            slots = [r["slot"] for r in db.rows("SELECT slot FROM instances WHERE name=?", (s_client,))]
            where.append("g.instance IN (%s)" % ",".join("?" * len(slots)) if slots else "0=1"); args += slots
    for term in q.split():   # every word must appear in the title, the release name or the indexer
        like = "%" + term.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
        where.append("(g.media_title LIKE ? ESCAPE '\\' OR g.release_title LIKE ? ESCAPE '\\' OR g.indexer LIKE ? ESCAPE '\\')")
        args += [like, like, like]
    if outcome != "all": where.append("g.outcome=?"); args.append(outcome)
    if counted: where.append("g.excluded=?"); args.append(1 if counted == "excluded" else 0)
    if flag == "scheduled": where.append("g.id IN (SELECT grab_id FROM probes WHERE status IN ('scheduled','running'))")
    elif flag: where.append("g.id IN (SELECT value FROM json_each(?))"); args.append(json.dumps(lineup.grab_ids(flag)))
    if indexer: where.append("g.indexer=?"); args.append(indexer)
    if inst: where.append("g.instance=?"); args.append(inst)
    if d_from: where.append("g.grabbed_at>=?"); args.append(_local_day_utc(d_from))
    if d_to: where.append("g.grabbed_at<?"); args.append(_local_day_utc(d_to, 1))
    w = (" WHERE " + " AND ".join(where)) if where else ""
    total = db.row("SELECT COUNT(*) n FROM grabs g" + w, args)["n"]
    pages = max(1, -(-total // per)); page = min(page, pages)
    order = f"{GRAB_SORTS[sort]} {'DESC' if desc else 'ASC'}, g.id DESC"
    rows = db.rows(f"SELECT g.* FROM grabs g{w} ORDER BY {order} LIMIT ? OFFSET ?", args + [per, (page - 1) * per])
    names = store.instance_names()
    by_grab = {}
    if rows:   # the checks of every grab on this page, in one query
        ids = [g["id"] for g in rows]
        for p in db.rows(f"SELECT id,grab_id,label,status FROM probes WHERE grab_id IN ({','.join('?' * len(ids))}) ORDER BY due_at", ids):
            by_grab.setdefault(p["grab_id"], []).append(p)
        flags = lineup.check_flags([p["id"] for ps in by_grab.values() for p in ps if p["status"] == "done"])
        for ps in by_grab.values():
            for p in ps:
                p["flag"] = (flags.get(p["id"]) or {}).get("flag")
                p["reviewed"] = bool((flags.get(p["id"]) or {}).get("reviewed"))
    for g in rows:
        g["instance_name"] = names.get(g["instance"], g["instance"])
        g["probes"] = by_grab.get(g["id"], [])
    all_inst = [r["instance"] for r in db.rows("SELECT DISTINCT instance FROM grabs")]
    f = {"q": q, "outcome": outcome, "counted": counted, "checks": flag, "indexer": indexer, "instance": inst, "from": d_from, "to": d_to, "sort": sort, "dir": "desc" if desc else "asc", "per": per,
         "credit": s_credit, "by": s_by, "days": s_days or "", "source": s_src, "client": s_client}
    filtered = bool(q or outcome != "all" or counted or flag or indexer or inst or d_from or d_to or s_credit or s_days or s_src or s_client)
    early, final = cfg.OFFSETS[0][0], cfg.OFFSETS[-1][0]
    what = {"decisive_early": f"was the only indexer offering the top-ranked release at the {early} check",
            "decisive_final": f"was the only indexer offering the top-ranked release at the {final} check",
            "top_final": f"offered the top-ranked release at the {final} check, alone or tied with others",
            "seen_final": f"returned at least one usable release at the {final} check"}
    bits = ([window_label(s_days)] if s_days else []) + ({"radarr": ["Radarr only"], "sonarr": ["Sonarr only"]}.get(s_src, [])) + ([f"client {s_client}"] if s_client else [])
    scope_note = ((f"Grabs where {s_by} {what[s_credit]}" if s_credit else "Grabs") + (f" ({', '.join(bits)})" if bits else "")) if (s_credit or bits) else ""

    def url(**over):   # this view's address with some parameters changed; defaults and blanks are left out
        d = {**f, **over}
        keep = {k: v for k, v in d.items() if v not in ("", None) and not (k == "outcome" and v == "all") and not (k == "sort" and v == "when")
                and not (k == "dir" and v == "desc") and not (k == "per" and v == 50) and not (k == "page" and v == 1)}
        return "/grabs" + ("?" + urllib.parse.urlencode(keep) if keep else "")
    here = _view_query(url().partition("?")[2])
    return T.TemplateResponse(request, "grabs.html", {"url": url, "views": grab_views(), "here_query": here,
        "grabs": rows, "f": f, "total": total, "page": page, "pages": pages, "filtered": filtered, "scope_note": scope_note,
        "first": (page - 1) * per + 1 if total else 0, "last": min(page * per, total), "sizes": GRAB_PAGE_SIZES,
        "indexers": [r["indexer"] for r in db.rows("SELECT DISTINCT indexer FROM grabs WHERE indexer IS NOT NULL AND indexer<>'' ORDER BY indexer COLLATE NOCASE")],
        "instances": sorted(((i, names.get(i, i)) for i in all_inst), key=lambda x: x[1].lower()), "outcomes": GRAB_OUTCOMES,
        "counted_opts": GRAB_COUNTED, "flag_opts": GRAB_FLAGS, "n_flagged_counted": _flagged_counted(),
        "flash": {"1": "Grabs with an incomplete check are now excluded from statistics."}.get(qp.get("excluded_flagged", ""))})

# ---- saved views on the Grabs page (issue #25): a name and the filters of the address, nothing else
GRAB_VIEWS = "grab_views"      # Settings key: JSON list of {"id", "name", "q"}
VIEW_KEYS = ("q", "outcome", "counted", "checks", "indexer", "instance", "from", "to", "sort", "dir", "per", "credit", "by", "days", "source", "client")
MAX_VIEWS, VIEW_NAME_LEN = 25, 60

def _view_query(qs):
    """A Grabs address query reduced to its filters (no page number), in a fixed order so two equal views compare equal."""
    got = dict(urllib.parse.parse_qsl(qs or "", keep_blank_values=False))
    return urllib.parse.urlencode([(k, got[k][:200]) for k in VIEW_KEYS if got.get(k)])

def grab_views():
    try:
        v = json.loads(settings.get(GRAB_VIEWS, "") or "[]")
    except ValueError:
        return []
    return [x for x in v if isinstance(x, dict) and isinstance(x.get("id"), int) and x.get("name")] if isinstance(v, list) else []

def _put_views(v):
    settings.put(GRAB_VIEWS, json.dumps(v))

def _view_name(f):
    return " ".join((f.get("name") or "").split())[:VIEW_NAME_LEN]

def _views_back(u):
    return u if isinstance(u, str) and (u == "/grabs" or u.startswith("/grabs?")) else "/grabs"

@app.post("/grabs/views")
async def grab_view_save(request: Request):
    """Save the filters on screen under a name. Saving under a name that exists replaces that view's filters."""
    f = await _form(request)
    name, q = _view_name(f), _view_query(f.get("query", ""))
    views = grab_views()
    if name:
        same = next((x for x in views if x["name"].lower() == name.lower()), None)
        if same:
            same.update(name=name, q=q)
        elif len(views) < MAX_VIEWS:
            views.append({"id": max((x["id"] for x in views), default=0) + 1, "name": name, "q": q})
        _put_views(views)
    return RedirectResponse("/grabs" + ("?" + q if q else ""), status_code=303)

@app.post("/grabs/views/{vid}/rename")
async def grab_view_rename(request: Request, vid: int):
    f = await _form(request)
    name, views = _view_name(f), grab_views()
    v = next((x for x in views if x["id"] == vid), None)
    if v and name and not any(x["name"].lower() == name.lower() and x["id"] != vid for x in views):
        v["name"] = name
        _put_views(views)
    return RedirectResponse(_views_back(f.get("back")), status_code=303)

@app.post("/grabs/views/{vid}/delete")
async def grab_view_delete(request: Request, vid: int):
    f = await _form(request)
    _put_views([x for x in grab_views() if x["id"] != vid])
    return RedirectResponse(_views_back(f.get("back")), status_code=303)

def _flagged_counted():
    """Grabs with an incomplete check that are still counted: what "Exclude flagged checks" would exclude."""
    ids = lineup.grab_ids("incomplete")
    if not ids:
        return 0
    return db.row("SELECT count(*) n FROM grabs WHERE excluded=0 AND id IN (SELECT value FROM json_each(?))", (json.dumps(ids),))["n"]

@app.post("/grabs/exclude-flagged")
def grabs_exclude_flagged():
    """Exclude every grab that has a check flagged incomplete. Each can be included again on its own page."""
    n = lineup.exclude_flagged()
    log.info("excluded %d grab(s) with an incomplete check", n)
    return RedirectResponse("/grabs?checks=incomplete&excluded_flagged=1", status_code=303)

@app.post("/grabs/{gid}/review")
async def grab_review(request: Request, gid: int):
    """Issue #24: mark an incomplete check as reviewed (or undo it). It still counts either way; nothing is deleted."""
    f = await _form(request)
    p = db.row("SELECT * FROM probes WHERE grab_id=? AND label=?", (gid, f.get("label", "")))
    if not p:
        raise HTTPException(404)
    if f.get("reviewed") == "1":
        if (lineup.check_flags([p["id"]]).get(p["id"]) or {}).get("flag") == "incomplete":
            db.run("UPDATE probes SET flag_reviewed=? WHERE id=?", (store.iso(store.now()), p["id"]))
    else:
        db.run("UPDATE probes SET flag_reviewed=NULL WHERE id=?", (p["id"],))
    return RedirectResponse(f"/grabs/{gid}#check-{urllib.parse.quote(p['label'])}", status_code=303)

@app.post("/grabs/{gid}/exclude")
async def grab_exclude(request: Request, gid: int):
    """Leave one grab out of every statistic (or put it back). Nothing is deleted."""
    f = await _form(request)
    if not db.row("SELECT 1 FROM grabs WHERE id=?", (gid,)):
        raise HTTPException(404)
    db.run("UPDATE grabs SET excluded=? WHERE id=?", (1 if f.get("excluded") == "1" else 0, gid))
    return RedirectResponse(f"/grabs/{gid}#exclude", status_code=303)

def _rerun_until(p):
    """The early check can only be run again shortly after its time (the same grace as a late early check): later, a search
    shows who caught up, which is the final check's job. None for the final check (no limit)."""
    if len(cfg.OFFSETS) > 1 and p["label"] == cfg.OFFSETS[0][0]:
        return store.parse(p["due_at"]) + timedelta(minutes=cfg.PROBE_GRACE_MIN)
    return None

def _can_rerun(g, p):
    """The final check can be run again at any time; the early check only until _rerun_until."""
    if p["label"] not in (cfg.OFFSETS[0][0], cfg.OFFSETS[-1][0]):
        return False
    until = _rerun_until(p)
    return bool(p["status"] in ("done", "error") and g["outcome"] != "failed" and g["instance"] in CLIENTS and not cfg.DEMO
                and (until is None or store.now() <= until))

@app.post("/grabs/{gid}/recheck")
async def grab_recheck(request: Request, gid: int):
    f = await _form(request)
    label = f.get("label") or cfg.OFFSETS[-1][0]          # older pages post no label: the final check
    g = db.row("SELECT * FROM grabs WHERE id=?", (gid,))
    p = db.row("SELECT * FROM probes WHERE grab_id=? AND label=?", (gid, label)) if g else None
    if not p:
        raise HTTPException(404)
    if _can_rerun(g, p):
        store.request_rerun(p["id"])
        log.info("grab %d: %s check queued to run again", gid, p["label"])
    return RedirectResponse(f"/grabs/{gid}#check-{urllib.parse.quote(p['label'])}", status_code=303)

SHOW_OTHERS = 5     # grab page: rows shown per check besides the Top ones, before "Show all"

def _formats(stored):
    try:
        v = json.loads(stored) if stored else []
    except ValueError:
        return []
    return [str(n) for n in v] if isinstance(v, list) else []

@app.get("/grabs/{gid}")
def grab(request: Request, gid: int, show: str = ""):
    expand = show       # the label of a check to show in full (the "Show all" link, for browsers without script)
    g = db.row("SELECT * FROM grabs WHERE id=?", (gid,))
    if not g:
        raise HTTPException(404)
    g["instance_name"] = store.instance_names().get(g["instance"], g["instance"])
    g["formats"] = _formats(g.get("cf_names"))
    probes = db.rows("SELECT * FROM probes WHERE grab_id=? ORDER BY due_at", (gid,))
    # the grab's own indexer is "known" if it has returned results in any check (guards against a name that is spelled differently)
    known = bool(g["indexer"]) and bool(db.row("SELECT 1 FROM candidates WHERE indexer=? LIMIT 1", (g["indexer"],)))
    for p in probes:
        c = db.rows("SELECT * FROM candidates WHERE probe_id=?", (p["id"],))
        p["own_empty"] = bool(known and p["status"] == "done" and not any(x["indexer"] == g["indexer"] for x in c))
        base = analysis.tier_bases(c)
        c.sort(key=lambda x: (analysis.tier_of(x, base), x["cf_score"] or 0), reverse=True)
        for x in c:
            x["rejections"] = json.loads(x["rejections"] or "[]")
            x["formats"] = _formats(x.get("cf_names"))
            x["eligible"] = not x["is_pack"] and analysis.eligible(x["rejections"], cfg.IGNORABLE)
            x["why"] = analysis.excluded_reason(x["rejections"], x["is_pack"], cfg.IGNORABLE)
        a = analysis.analyze(c)
        p["cands"], p["a"] = c, a
        for x in c:      # "Top" only for a release that counts and matches its indexer's best rank
            x["is_top"] = bool(a and x["eligible"] and x["indexer"] in a["top"]
                               and (analysis.tier_of(x, base), x["cf_score"] or 0) == a["best"][x["indexer"]]["rank"])
        for x in c:
            if x["is_pack"]:
                x["rejections"] = x["rejections"] + ["(pack / multi-episode: not compared)"]
            x["is_decisive"] = bool(x["is_top"] and a and a["decisive"])
        # Top rows first (they always show), then the rest in rank order: only the first few of those, unless asked for all
        c.sort(key=lambda x: not x["is_top"])
        rest = 0
        for x in c:
            if not x["is_top"]:
                rest += 1
                x["more"] = rest > SHOW_OTHERS and expand != p["label"]
        p["n_more"] = sum(1 for x in c if x.get("more"))
    flags = lineup.check_flags([p["id"] for p in probes if p["status"] == "done"])
    for p in probes:
        p["lineup"] = flags.get(p["id"])
        p["can_rerun"] = _can_rerun(g, p)
        until = _rerun_until(p)
        p["rerun_until"] = store.iso(until) if until else None
    st = (indexers.activity().get(g["indexer"]) or {}).get("state") if not cfg.DEMO and g["indexer"] else None
    return T.TemplateResponse(request, "grab.html", {"g": g, "probes": probes, "ix_state": st if st in ("removed", "disabled") else None,
                                                     "rerun_confirm": "Search your indexers now and replace this check's results?"})
