"""The "a newer version is available" notice.

Once a day IndexWatch asks GitHub for the latest release and compares its version number with the one it is running.
The request carries nothing about your setup: no grabs, indexers, instances or settings, only the app name and version
in the User-Agent header. GitHub sees your server's address, as with any web request.

Settings > Updates turns it off. When it is off, or in demo mode, or in a build without a version number (a local
build), IndexWatch makes no connection at all.
"""
import logging, re, threading, time
import httpx
from . import config as cfg, db

log = logging.getLogger("indexwatch")
REPO = "electrobento/indexwatch"
API = f"https://api.github.com/repos/{REPO}/releases/latest"
PAGE = f"https://github.com/{REPO}/"
OK_EVERY, RETRY_EVERY = 24 * 3600, 6 * 3600          # seconds: after a good check, and after a failed one
STATE = {"latest": "", "url": "", "checked_at": 0.0, "ok": None, "error": ""}
stop = threading.Event()
_lock = threading.Lock()

def parse(v):
    """'v1.2.3' or '1.2.3' -> (1, 2, 3); anything else (dev, 1.2, 1.2.3-rc1) -> None. Parts are numbers, so 0.10 > 0.9."""
    m = re.fullmatch(r"v?(\d+)\.(\d+)\.(\d+)", (v or "").strip())
    return tuple(int(x) for x in m.groups()) if m else None

def newer(latest, current):
    a, b = parse(latest), parse(current)
    return bool(a and b and a > b)

def enabled():
    """Whether this process may contact GitHub at all."""
    return bool(cfg.UPDATE_CHECK and not cfg.DEMO and parse(cfg.VERSION))

def load():
    """Read the last result back from the database (it survives restarts, so a restart does not cause a new request)."""
    kv = {r["k"]: r["v"] for r in db.rows("SELECT k,v FROM kv WHERE k LIKE 'update_%'")}
    try:
        STATE["checked_at"] = float(kv.get("update_checked_at", 0) or 0)
    except ValueError:
        STATE["checked_at"] = 0.0
    STATE["latest"], STATE["url"] = kv.get("update_latest", ""), kv.get("update_url", "")
    STATE["ok"] = {"1": True, "0": False}.get(kv.get("update_ok", ""))
    STATE["error"] = kv.get("update_error", "")

def _save():
    for k, v in (("update_checked_at", STATE["checked_at"]), ("update_latest", STATE["latest"]), ("update_url", STATE["url"]),
                 ("update_ok", "1" if STATE["ok"] else "0"), ("update_error", STATE["error"])):
        db.run("INSERT INTO kv(k,v) VALUES(?,?) ON CONFLICT(k) DO UPDATE SET v=excluded.v", (k, str(v)))

def due(now=None):
    if not enabled():
        return False
    age = (time.time() if now is None else now) - STATE["checked_at"]
    return age >= (OK_EVERY if STATE["ok"] else RETRY_EVERY)

def check(transport=None, now=None):
    """Ask GitHub now. Never raises: a failure is remembered and shown on the Settings page. Returns True if it asked."""
    if not enabled():
        return False
    with _lock:
        try:
            with httpx.Client(timeout=8, transport=transport, follow_redirects=False) as c:
                r = c.get(API, headers={"Accept": "application/vnd.github+json", "User-Agent": f"IndexWatch/{cfg.VERSION}"})
            if r.status_code == 404:                         # no release published yet
                tag, url = "", ""
            elif r.status_code == 200:
                j = r.json()
                tag, url = str(j.get("tag_name") or ""), str(j.get("html_url") or "")
                if parse(tag) is None:
                    tag, url = "", ""
            else:
                raise RuntimeError(f"GitHub answered {r.status_code}")
            STATE.update(latest=tag.lstrip("v"), url=url if url.startswith(PAGE) else PAGE + "releases", ok=True, error="")
        except Exception as e:
            STATE.update(ok=False, error=f"{type(e).__name__}: {str(e)[:120]}")
            log.info("update check failed (%s); will retry later", STATE["error"])
        STATE["checked_at"] = time.time() if now is None else now
        try:
            _save()
        except Exception:
            log.exception("could not store the update check result")
    return True

def notice():
    """What the banner shows, or None."""
    if not enabled() or not newer(STATE["latest"], cfg.VERSION):
        return None
    return {"latest": STATE["latest"], "current": cfg.VERSION, "url": STATE["url"] or PAGE + "releases"}

def status():
    """For the Settings page."""
    return {"version": cfg.VERSION, "release": cfg.RELEASE, "dev": parse(cfg.VERSION) is None, "on": bool(cfg.UPDATE_CHECK), "demo": cfg.DEMO,
            "latest": STATE["latest"], "ok": STATE["ok"], "error": STATE["error"],
            "checked_at": STATE["checked_at"], "newer": newer(STATE["latest"], cfg.VERSION)}

def _loop():
    if stop.wait(30):                    # let the app finish starting first
        return
    while not stop.is_set():
        try:
            if due():
                check()
        except Exception:
            log.exception("update check error")
        stop.wait(3600)

def start():
    if cfg.DEMO:
        return
    load()
    threading.Thread(target=_loop, daemon=True, name="updates").start()
