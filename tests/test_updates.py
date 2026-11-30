"""Update notice: asks GitHub at most daily, sends nothing about the setup, can be turned off, and never runs in dev/demo."""
import json, os, re, sys, tempfile, time
ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
sys.path.insert(0, ROOT)
os.environ.update({"DATA_DIR": tempfile.mkdtemp(), "INDEXWATCH_VERSION": "v0.3.0"})
ok = []
def check(c, msg):
    ok.append(bool(c)); print(("PASS " if c else "FAIL ") + msg)
import httpx
from urllib.parse import urlencode
from app import config as cfg, db, main, settings, updates
from fastapi.testclient import TestClient

FORM = {"content-type": "application/x-www-form-urlencoded"}
check(cfg.VERSION == "0.3.0", "the version comes from the environment, without a leading v")
P = updates.parse
check(P("v0.4.0") == (0, 4, 0) and P("0.10.2") == (0, 10, 2) and P("dev") is None and P("1.2") is None and P("0.4.0-rc1") is None and P("") is None and P(None) is None,
      "version parsing: v prefix ok; dev, two-part and pre-release tags are not versions")
N = updates.newer
check(N("0.10.0", "0.9.0") and N("0.4.0", "0.3.9") and N("1.0.0", "0.99.99") and not N("0.3.0", "0.3.0") and not N("0.2.9", "0.3.0") and not N("0.4.0", "dev") and not N("garbage", "0.3.0"),
      "versions compare as numbers (0.10 is newer than 0.9), and nothing is 'newer' than a dev build")

calls = []
def transport(status=200, body=None, boom=None):
    def h(req):
        calls.append(req)
        if boom: raise boom
        return httpx.Response(status, json=body if body is not None else {})
    return httpx.MockTransport(h)
REL = {"tag_name": "v0.4.0", "html_url": "https://github.com/electrobento/indexwatch/releases/tag/v0.4.0"}

with TestClient(main.app, follow_redirects=False) as cl:
    cl.post("/setup", content=urlencode({"password": "longenough1", "again": "longenough1"}), headers=FORM)
    check(cfg.UPDATE_CHECK and updates.enabled() and settings.current()["update_check"] == "1", "on by default (also for an install that never had the setting)")
    T0 = 1_000_000.0
    check(updates.due(T0), "never checked: due")
    check(updates.check(transport(200, REL), now=T0) is True, "a check runs")
    req = calls[-1]
    check(len(calls) == 1 and req.method == "GET" and str(req.url) == "https://api.github.com/repos/electrobento/indexwatch/releases/latest"
          and not req.content and req.url.query == b"" and req.headers["user-agent"] == "IndexWatch/0.3.0",
          "one GET to the releases API: no body, no query, only the app name and version in the User-Agent")
    sent = " ".join(f"{k}:{v}" for k, v in req.headers.items()).lower()
    check("authorization" not in sent and "cookie" not in sent and "x-api-key" not in sent, "no credentials of any kind are sent")
    check(updates.STATE["latest"] == "0.4.0" and updates.STATE["ok"] and updates.notice() == {"latest": "0.4.0", "current": "0.3.0", "url": REL["html_url"]}, "newer release found")
    kv = {r["k"]: r["v"] for r in db.rows("SELECT k,v FROM kv WHERE k LIKE 'update_%'")}
    check(kv["update_latest"] == "0.4.0" and kv["update_ok"] == "1", "the result is stored, so a restart does not ask again")
    updates.STATE.update(latest="", url="", checked_at=0.0, ok=None); updates.load()
    check(updates.STATE["latest"] == "0.4.0" and updates.STATE["checked_at"] == T0 and updates.STATE["ok"] is True, "...and loaded back after a restart")
    check(not updates.due(T0 + 23 * 3600) and updates.due(T0 + 25 * 3600), "asks again after a day, not before")

    # the banner
    t = cl.get("/").text
    check('id="update-banner"' in t and "IndexWatch 0.4.0 is available" in t and "You have 0.3.0" in t and REL["html_url"] in t and "docker compose pull" in t, "banner on the dashboard with the link and the update command")
    check("IndexWatch 0.3.0</footer>" in t, "the footer shows the running version")
    check('id="update-banner"' not in cl.get("/login").text, "no banner on the bare pages")
    for latest in ("0.3.0", "0.2.0"):
        updates.STATE["latest"] = latest
        check(updates.notice() is None and 'id="update-banner"' not in cl.get("/").text, f"no banner when the latest is {latest} (not newer)")
    updates.STATE["latest"] = "0.4.0"

    # other answers
    calls.clear()
    updates.check(transport(200, {"tag_name": "v0.5.0-rc1", "html_url": REL["html_url"]}), now=T0)
    check(updates.STATE["latest"] == "" and updates.notice() is None, "a pre-release tag is ignored")
    updates.check(transport(200, {"tag_name": "v0.4.0", "html_url": "https://evil.example/x"}), now=T0)
    check(updates.STATE["latest"] == "0.4.0" and updates.notice()["url"] == "https://github.com/electrobento/indexwatch/releases", "a link that is not on the project's GitHub page is replaced")
    updates.check(transport(404), now=T0)
    check(updates.STATE["ok"] and updates.STATE["latest"] == "" and updates.notice() is None, "404 (no release yet) is fine and shows nothing")
    for label, tr in (("500", transport(500)), ("rate limit 403", transport(403)), ("no connection", transport(boom=httpx.ConnectError("down"))),
                      ("timeout", transport(boom=httpx.ReadTimeout("slow")))):
        updates.STATE.update(latest="0.4.0", ok=True)
        r = updates.check(tr, now=T0)
        check(r is True and updates.STATE["ok"] is False and updates.STATE["error"] and cl.get("/").status_code == 200, f"{label}: remembered quietly, the pages keep working")
    check(not updates.due(T0 + 5 * 3600) and updates.due(T0 + 7 * 3600), "after a failure it retries in hours, not minutes")
    t = cl.get("/settings").text
    check("could not reach GitHub" in t, "the Settings page says the last check failed")
    updates.check(transport(200, REL), now=T0)

    # the switch
    calls.clear()
    r = cl.post("/settings", content=urlencode({"section": "updates"}), headers=FORM)    # box unticked: nothing arrives
    check(r.status_code == 303 and settings.get("update_check") == "0" and cfg.UPDATE_CHECK is False, "unticking the box and saving turns it off at once")
    check(updates.notice() is None and 'id="update-banner"' not in cl.get("/").text, "off: no banner")
    check(updates.check(transport(200, REL)) is False and not updates.due(0) and calls == [], "off: no request is made, and none is due")
    r = cl.post("/settings/update-check"); check(r.status_code == 303 and not calls, "off: 'Check now' makes no request either")
    t = cl.get("/settings").text
    check("Update checks are off" in t and "Check now" not in t and 'name="update_check" value="1" checked' not in t, "off: the page says so and hides Check now")
    for sec, body in (("display", {"tz": "UTC"}), ("checks", {"probe_offsets": "5m, 24h", "min_sample": "30", "confirm_offsets": "1"}),
                      ("syncing", {"sync_minutes": "5", "backfill_days": "90"}), ("webhooks", {"public_url": ""})):
        cl.post("/settings", content=urlencode({"section": sec, **body}), headers=FORM)
    check(settings.get("update_check") == "0", "saving the other sections does not switch it back on")
    cl.post("/settings", content=urlencode({"tz": "UTC", "sync_minutes": "5", "backfill_days": "90", "min_sample": "30", "probe_offsets": "5m, 24h", "ignorable_rejections": "x"}), headers=FORM)
    check(settings.get("update_check") == "0", "a post without sections does not touch it")
    r = cl.post("/settings", content=urlencode({"section": "updates", "update_check": "1"}), headers=FORM)
    check(settings.get("update_check") == "1" and cfg.UPDATE_CHECK is True and 'name="update_check" value="1" checked' in cl.get("/settings").text, "ticking the box and saving turns it on")
    cl.post("/settings", content=urlencode({"section": "display", "tz": "UTC"}), headers=FORM)
    check(settings.get("update_check") == "1", "saving another section does not switch it off")
    cl.post("/settings/defaults", content="", headers=FORM)
    check(settings.get("update_check") == "1", "Restore defaults leaves it alone")

    # Check now
    real = updates.httpx.Client
    class Fake:
        def __init__(self, **kw): self.c = real(**{**kw, "transport": transport(200, REL)})
        def __enter__(self): return self.c.__enter__()
        def __exit__(self, *a): return self.c.__exit__(*a)
    updates.httpx.Client = Fake
    updates.STATE.update(latest="", url="", checked_at=0.0, ok=None)
    calls.clear()
    t = cl.get("/settings").text
    check("No check has run yet" in t and "Check now" in t, "on, never checked: the page says so and offers Check now")
    r = cl.post("/settings/update-check")
    t = cl.get("/settings").text
    check(r.status_code == 303 and r.headers["location"] == "/settings#updates" and len(calls) == 1 and "0.4.0 is available" in t, "Check now asks once and the page shows the result")
    updates.httpx.Client = real

    # dev builds and the demo never connect
    cfg.VERSION = "dev"; calls.clear()
    check(not updates.enabled() and updates.check(transport(200, REL)) is False and updates.notice() is None and not calls, "a build without a version number never connects")
    check("development build" in cl.get("/settings").text, "...and the Settings page says why")
    cfg.VERSION = "0.3.0"; cfg.DEMO = True
    check(not updates.enabled() and updates.check(transport(200, REL)) is False and updates.notice() is None and updates.start() is None and not calls, "the demo never connects")
    cfg.DEMO = False
print(f"{sum(ok)}/{len(ok)} checks passed"); sys.exit(0 if all(ok) else 1)
