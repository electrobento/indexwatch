"""First-start setup guide: flow, skipping, connecting an instance, the live webhook check, reopening."""
import os, sys, tempfile, re
ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
sys.path.insert(0, ROOT)
os.environ.update({"DATA_DIR": tempfile.mkdtemp()})
ok = []
def check(c, msg):
    ok.append(bool(c)); print(("PASS " if c else "FAIL ") + msg)
import httpx
from urllib.parse import urlencode
from app import arr, config as cfg, db, main, settings
from fastapi.testclient import TestClient

def handler(req):
    if req.url.host == "good-radarr": return httpx.Response(200, json={"appName": "Radarr", "version": "5.14.0.1"})
    if req.url.host == "badkey": return httpx.Response(401)
    return httpx.Response(404)
arr.TRANSPORT = httpx.MockTransport(handler)
FORM = {"content-type": "application/x-www-form-urlencoded"}
def post(cl, path, **kw): return cl.post(path, content=urlencode(kw), headers=FORM)

with TestClient(main.app, follow_redirects=False) as cl:
    r = cl.get("/setup"); check("Step 1 of 6" in r.text and "Choose a password" in r.text, "setup page is step 1 of the guide")
    check("home network" in r.text and "do not expose it to the internet" in r.text, "setup page says it is for the home network only")
    check(cl.get("/wizard/stack").status_code == 303, "the guide needs the login like every other page")
    r = post(cl, "/setup", password="longenough1", again="longenough1")
    check(r.status_code == 303 and r.headers["location"] == "/wizard/stack", "after choosing a password you land on the guide")
    r = cl.get("/wizard/stack")
    check(r.status_code == 200 and "Step 2 of 6" in r.text and "Prowlarr" in r.text and "NZBHydra2" in r.text and "Directly in Radarr and Sonarr" in r.text and "Avoid one combined entry" in r.text,
          "step 2 explains the three good setups and warns against a combined entry")
    check("Skip the setup guide" in r.text and 'href="/wizard/connect"' in r.text, "every step can be skipped")
    check(cl.get("/wizard").headers["location"] == "/wizard/stack" and cl.get("/wizard/nope").status_code == 404, "/wizard opens step 2; unknown steps are 404")
    # connect
    r = cl.get("/wizard/connect"); check("Step 3 of 6" in r.text and 'aria-disabled="true"' in r.text and "Add at least one instance" in r.text, "connect step: Continue is disabled until one instance exists (skip stays)")
    r = post(cl, "/instances/add", wizard="1", app="radarr", name="Movies", url="http://badkey:7878", api_key="k", action="save")
    check(r.status_code == 400 and "API key was rejected" in r.text and "Step 3 of 6" in r.text and 'name="wizard"' in r.text, "wizard: a failing connection is explained inside the guide")
    r = post(cl, "/instances/add", wizard="1", app="radarr", name="Movies", url="http://good-radarr:7878", api_key="k", action="test")
    check(r.status_code == 200 and "Step 3 of 6" in r.text and "Radarr" in r.text and db.row("SELECT COUNT(*) n FROM instances")["n"] == 0, "wizard: Test connection shows the result and saves nothing")
    check('name="api_key" value="k"' in r.text, "wizard: after Test connection the typed API key is still in the field (the reported bug)")
    check('name="backfill_days"' in r.text and 'value="90"' in r.text, "wizard: the connect step asks how many days of history to read (default 90)")
    r = post(cl, "/instances/add", wizard="1", app="radarr", name="Movies", url="http://good-radarr:7878", api_key="k", backfill_days="0", action="save")
    check(r.status_code == 400 and "Backfill days must be a number from 1 to 3650" in r.text and db.row("SELECT COUNT(*) n FROM instances")["n"] == 0
          and 'name="backfill_days"' in r.text and 'value="0"' in r.text, "wizard: a bad number of days is refused with a message, and nothing is saved")
    r = post(cl, "/instances/add", wizard="1", app="radarr", name="Movies", url="http://good-radarr:7878", api_key="k", backfill_days="30", action="test")
    check(settings.get("backfill_days") in (None, "90"), "wizard: Test connection does not change the setting")
    r = post(cl, "/instances/add", wizard="1", app="radarr", name="Movies", url="http://good-radarr:7878", api_key="k", backfill_days="30", action="save")
    check(settings.get("backfill_days") == "30" and cfg.BACKFILL_DAYS == 30, "wizard: the chosen days of history are saved and used for the first read")
    check(r.status_code == 303 and r.headers["location"] == "/wizard/connect?added=radarr", f"wizard: adding returns to the guide: {r.headers.get('location')}")
    r = cl.get("/wizard/connect?added=radarr"); check("Added" in r.text and "Movies" in r.text and 'aria-disabled="true"' not in r.text, "the added instance is listed and Continue is enabled")
    r = post(cl, "/instances/add", app="sonarr", name="TV", url="http://good-radarr:8989", api_key="k", action="save_anyway")
    check(r.status_code == 303 and r.headers["location"].startswith("/instances?done=added"), "adding from the Instances page still goes back there")
    # webhooks
    tok = settings.get("webhook_token")
    r = cl.get("/wizard/webhooks")
    check("Step 4 of 6" in r.text and f"/webhook/radarr?token={tok}" in r.text and f"/webhook/sonarr?token={tok}" in r.text and "On Grab" in r.text and "Waiting for a test from Movies" in r.text, "webhooks step: address per instance with the token, instructions, waiting status")
    r = post(cl, "/wizard/webhooks", public_url="indexwatch:8080"); check(r.status_code == 400 and "http" in r.text and settings.get("public_url") in ("", None), "bad address is refused with a message; nothing saved")
    r = post(cl, "/wizard/webhooks", public_url="http://indexwatch:8080/"); check(r.status_code == 303 and settings.get("public_url") == "http://indexwatch:8080", "address saved (trailing slash tidied)")
    r = cl.get("/wizard/webhooks?saved=1"); check(f"http://indexwatch:8080/webhook/radarr?token={tok}" in r.text and "Saved." in r.text, "webhook addresses now use the saved address")
    st = cl.get("/wizard/status.json").json(); check(st["radarr"]["seen"] is None, "status: nothing received yet")
    check(cl.post(f"/webhook/radarr?token={tok}", json={"eventType": "Test"}).status_code == 200, "a Test event from Radarr is accepted")
    st = cl.get("/wizard/status.json").json()
    check(st["radarr"]["seen"] and st["radarr"]["local"] and st["sonarr"]["seen"] is None, f"status: Radarr's test is recorded, Sonarr's is not: {st}")
    check("Received at" in cl.get("/wizard/webhooks").text and cl.post("/webhook/radarr?token=wrong", json={"eventType": "Test"}).status_code == 401, "the page shows it; a wrong token is still refused")
    st2 = cl.get("/wizard/status.json").json(); check(st2 == st, "a refused request is not counted as received")
    # timezone
    r = cl.get("/wizard/timezone"); check("Step 5 of 6" in r.text and 'data-detect="1"' in r.text and "<b>5m</b>" in r.text and "<b>24h</b>" in r.text and "early check" in r.text, "timezone step: browser detection enabled, check times explained")
    r = post(cl, "/wizard/timezone", tz="Mars/Olympus"); check(r.status_code == 400 and settings.get("tz") != "Mars/Olympus", "bad timezone refused")
    r = post(cl, "/wizard/timezone", tz="America/Denver"); check(r.status_code == 303 and r.headers["location"] == "/wizard/done" and settings.get("tz") == "America/Denver", "timezone saved, on to the last step")
    check('data-detect="0"' in cl.get("/wizard/timezone").text, "a chosen timezone is not overwritten by browser detection")
    r = cl.get("/wizard/done")
    check("Step 6 of 6" in r.text and "Movies" in r.text and "webhook received" in r.text and "no webhook received yet" in r.text and "America/Denver" in r.text and "Open the dashboard" in r.text, "last step summarises instances, webhooks and timezone")
    check("Keep it internal" in r.text and "VPN" in r.text, "last step repeats: internal use only")
    # reopen
    check('href="/wizard"' in cl.get("/settings").text, "Settings links to the setup guide")
    check(cl.get("/wizard/stack").status_code == 200, "the guide can be reopened any time")
    # nothing forces it on an existing install
    check(cl.get("/").status_code == 200 and cl.get("/instances").status_code == 200, "the dashboard is not blocked by the guide")
    settings.put("x", 1)
    db.run("DELETE FROM instances")
    main.reload_clients()
    check('href="/wizard"' in cl.get("/").text, "empty dashboard offers the setup guide")
    # escaping
    r = post(cl, "/wizard/webhooks", public_url="<script>x</script>"); check("<script>x</script>" not in r.text, "typed values are escaped")
print(f"\n{sum(ok)}/{len(ok)} checks passed"); sys.exit(0 if all(ok) else 1)
