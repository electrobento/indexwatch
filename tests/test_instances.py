"""Instances page: Test connection, add / edit / disable / remove, live effect on the running app, history kept."""
import os, sys, tempfile, json, re
ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
sys.path.insert(0, ROOT)
os.environ.update({"DATA_DIR": tempfile.mkdtemp(), "WEBHOOK_TOKEN": "tok"})
import httpx
ok = []
def check(c, msg):
    ok.append(bool(c)); print(("PASS " if c else "FAIL ") + msg)

from app import arr, db, instances, main, settings, store, worker
from fastapi.testclient import TestClient

# ---------------------------------------------------------------- cleaning
check([arr.normalize_url(u) for u in ("http://h:7878/", "http://h:7878/api/v3", "https://h/sonarr/api/v3/", " http://h:1 ", "h:7878", "ftp://h", "http://", "javascript:alert(1)", "")]
      == ["http://h:7878", "http://h:7878", "https://h/sonarr", "http://h:1", None, None, None, None, None], "address cleaning: trailing slash and /api/v3 removed, non-http refused")
check([arr.clean_key(k) for k in ("abc123", " abc123 ", "a b", "a\nb", "", None, "kéy")] == ["abc123", "abc123", None, None, None, None, None], "API key cleaning: printable ASCII only, no spaces/newlines")

# ---------------------------------------------------------------- Test connection against a fake server
def handler(req: httpx.Request):
    host = req.url.host
    if host == "good-radarr": return httpx.Response(200, json={"appName": "Radarr", "version": "5.14.0.9383"})
    if host == "good-sonarr": return httpx.Response(200, json={"appName": "Sonarr", "version": "4.0.9.2244"})
    if host == "badkey": return httpx.Response(401)
    if host == "nopath": return httpx.Response(404)
    if host == "weird": return httpx.Response(200, text="<html>hi</html>")
    if host == "oops": return httpx.Response(500)
    if host == "slow": raise httpx.ConnectTimeout("t")
    if host == "refused": raise httpx.ConnectError("no")
    return httpx.Response(404)
arr.TRANSPORT = httpx.MockTransport(handler)
t = arr.test_connection
r = t("radarr", "http://good-radarr:7878", "k"); check(r["ok"] and "Radarr 5.14.0.9383 connected" in r["message"], f"connection ok shows version: {r['message']}")
r = t("radarr", "http://good-sonarr:8989", "k"); check(not r["ok"] and "Sonarr, not a Radarr" in r["message"], f"a Sonarr entered as Radarr is caught: {r['message']}")
r = t("sonarr", "http://good-radarr:7878", "k"); check(not r["ok"] and "Radarr, not a Sonarr" in r["message"], "a Radarr entered as Sonarr is caught")
check("API key was rejected" in t("radarr", "http://badkey", "k")["message"], "bad key explained")
check("URL base" in t("radarr", "http://nopath", "k")["message"], "404 explained (port / URL base)")
check("not like Radarr or Sonarr" in t("radarr", "http://weird", "k")["message"], "non-JSON answer explained")
check("HTTP 500" in t("radarr", "http://oops", "k")["message"], "other HTTP errors shown")
check("10 seconds" in t("radarr", "http://slow", "k")["message"], "timeout explained")
check("localhost" in t("radarr", "http://refused", "k")["message"], "connection refused explained, with the localhost hint")

# ---------------------------------------------------------------- validation and slots
db.init(); settings.bootstrap_from_env(); settings.apply()
TOK = settings.get("webhook_token")   # a fresh install generates its own token
v, e = instances.validate("radarr", "  Client   A ", "http://good-radarr:7878/", "key1"); check(v and v["name"] == "Client A" and v["url"] == "http://good-radarr:7878", "validate: name whitespace collapsed, url cleaned")
check(instances.validate("lidarr", "x", "http://h", "k")[1], "validate: unknown type refused")
check(instances.validate("radarr", "x", "nope", "k")[1] and instances.validate("radarr", "x", "http://h", "")[1], "validate: bad address / missing key refused")
check(instances.next_slot("radarr") == "radarr" and instances.next_slot("sonarr") == "sonarr", "first slots are radarr / sonarr")

# ---------------------------------------------------------------- the page, through the real app
FORM = {"content-type": "application/x-www-form-urlencoded"}
def post(cl, path, **kw):
    from urllib.parse import urlencode
    return cl.post(path, content=urlencode(kw), headers=FORM)
with TestClient(main.app, follow_redirects=False) as cl:
    check(cl.get("/instances").status_code == 303, "page needs the login")
    post(cl, "/setup", password="longenough1", again="longenough1")
    r = cl.get("/instances"); check(r.status_code == 200 and "No instances yet" in r.text and "Add an instance" in r.text, "empty page offers adding the first instance")
    check("Instances</a>" in r.text, "Instances is in the main menu")
    # add: refused until the test passes, unless saved anyway
    r = post(cl, "/instances/add", app="radarr", name="Client A", url="http://badkey:7878", api_key="k", action="save")
    check(r.status_code == 400 and "API key was rejected" in r.text and "Save anyway" in r.text and not db.rows("SELECT * FROM instances"), "add: a failing test blocks saving and offers 'Save anyway'; nothing stored")
    r = post(cl, "/instances/add", app="radarr", name="Client A", url="http://good-radarr:7878/", api_key="secretkey1234", action="test")
    check(r.status_code == 200 and "Radarr 5.14.0.9383 connected" in r.text and not db.rows("SELECT * FROM instances"), "add: Test connection shows the result and stores nothing")
    check('name="api_key" value="secretkey1234"' in r.text and r.headers.get("cache-control") == "no-store",
          "add: after Test connection the typed API key is still in the field (not wiped), and the page is not cached")
    r = post(cl, "/instances/add", app="radarr", name="Client A", url="http://badkey:7878", api_key="typedkey", action="save")
    check('name="api_key" value="typedkey"' in r.text, "add: after a failed save the typed API key is still in the field")
    r = post(cl, "/instances/add", app="radarr", name="Client A", url="http://good-radarr:7878/", api_key="secretkey1234", action="save")
    check(r.status_code == 303 and "done=added" in r.headers["location"], "add: saved after a good test")
    check(list(main.CLIENTS) == ["radarr"] and main.CLIENTS["radarr"].url == "http://good-radarr:7878", "add: takes effect at once, no restart")
    page = cl.get("/instances?done=added&slot=radarr").text
    check("Added “Client A”" in page and "Radarr &middot; radarr" in page.replace("·", "&middot;") and "••••••••1234" in page and "secretkey1234" not in page, "page shows the instance, masked key (last 4 only), full key never present")
    check(f"/webhook/radarr?token={TOK}" in page, "page shows the webhook address with the token")
    r = post(cl, "/instances/add", app="radarr", name="Again", url="http://good-radarr:7878", api_key="secretkey1234", action="save")
    check(r.status_code == 400 and "already added as" in r.text, "adding the same instance twice is refused")
    r = post(cl, "/instances/add", app="radarr", name="Jen's Radarr", url="http://good-radarr:7879", api_key="other", action="save_anyway")
    check(r.status_code == 303 and "radarr2" in db.row("SELECT group_concat(slot) s FROM instances")["s"], "add: 'Save anyway' stores a failing instance as radarr2")
    r = post(cl, "/instances/add", app="sonarr", name="<script>alert(1)</script>", url="http://good-sonarr:8989", api_key="sk", action="save")
    check(r.status_code == 303 and "sonarr" in main.CLIENTS, "add: Sonarr gets slot sonarr")
    page = cl.get("/instances").text
    check("<script>alert(1)</script>" not in page and "&lt;script&gt;alert(1)&lt;/script&gt;" in page, "names are escaped on the page")
    # webhook for the new slot works, unknown does not
    r = cl.post(f"/webhook/radarr2?token={TOK}", json={"eventType": "Test"}); check(r.status_code == 200, "webhook for a slot added in the browser works")
    # a grab on radarr2 with a scheduled check, to follow it through disable / enable / remove
    gid, gat, _ = store.upsert_grab(dict(source="radarr", instance="radarr2", media_id=5, media_title="M", download_id="D", release_title="R", indexer="IdxA", grabbed_at=store.iso(store.now()), kind="single"))
    db.run("INSERT INTO probes(grab_id,label,due_at,status) VALUES(?,?,?, 'scheduled')", (gid, "5m", store.iso(store.now() - __import__("datetime").timedelta(hours=3))))
    db.run("INSERT INTO probes(grab_id,label,due_at,status) VALUES(?,?,?, 'scheduled')", (gid, "24h", store.iso(store.now() + __import__("datetime").timedelta(hours=20))))
    # edit
    r = post(cl, "/instances/radarr/edit", name="Client A", url="http://good-radarr:7878", api_key="newtypedkey", action="test")
    check('name="api_key" value="newtypedkey"' in r.text, "edit: after Test connection a newly typed key stays in the field")
    r = post(cl, "/instances/radarr/edit", name="Client A", url="http://good-radarr:7878", api_key="", action="test")
    check('name="api_key" value=""' in r.text and "secretkey1234" not in r.text, "edit: with no new key the field stays empty and the stored key is never shown")
    r = post(cl, "/instances/radarr/edit", name="Client A (renamed)", url="http://good-radarr:7878", api_key="", action="save")
    row = db.row("SELECT * FROM instances WHERE slot='radarr'")
    check(r.status_code == 303 and row["name"] == "Client A (renamed)" and row["api_key"] == "secretkey1234", "edit: rename with a blank key keeps the stored key")
    check(main.CLIENTS["radarr"].key == "secretkey1234", "edit: rename leaves the running client alone")
    r = post(cl, "/instances/radarr/edit", name="Client A (renamed)", url="http://good-radarr:9999", api_key="newkey5678", action="save_anyway")
    check(main.CLIENTS["radarr"].url == "http://good-radarr:9999" and main.CLIENTS["radarr"].key == "newkey5678", "edit: new address and key reach the running client at once")
    r = post(cl, "/instances/radarr/edit", name="x", url="http://good-radarr:7879", api_key="other", action="save")
    check(r.status_code == 400 and "already added as" in r.text, "edit: cannot duplicate another instance")
    r = post(cl, "/instances/radarr/edit", name="x", url="nope", api_key="", action="save"); check(r.status_code == 400 and "http://" in r.text, "edit: bad address refused")
    check(post(cl, "/instances/nothere/edit", name="x", url="http://h", api_key="k").status_code == 404, "edit: unknown instance is a 404")
    r = cl.post("/instances/radarr/test"); check(r.status_code in (200,) and ("connected" in r.text or "rejected" in r.text or "Nothing answered" in r.text), "saved instance can be tested from its row")
    # disable / enable
    cl.post("/instances/radarr2/toggle")
    check("radarr2" not in main.CLIENTS and db.row("SELECT enabled FROM instances WHERE slot='radarr2'")["enabled"] == 0, "disable: instance leaves the running set")
    st = {r["label"]: r["status"] for r in db.rows("SELECT label,status FROM probes WHERE grab_id=?", (gid,))}
    check(st == {"5m": "scheduled", "24h": "scheduled"}, f"disable: its checks wait, they are not failed: {st}")
    cl.post("/instances/radarr2/toggle")
    st = {r["label"]: (r["status"], r["error"]) for r in db.rows("SELECT label,status,error FROM probes WHERE grab_id=?", (gid,))}
    check("radarr2" in main.CLIENTS and st["5m"][0] == "error" and "disabled" in st["5m"][1] and st["24h"][0] == "scheduled", f"enable: a check that fell due long ago is skipped (not run hours late as '5m'); future ones stay: {st}")
    # remove
    r = cl.post("/instances/radarr2/remove"); check(r.status_code == 303, "remove: ok")
    row = db.row("SELECT * FROM instances WHERE slot='radarr2'")
    check(row and row["removed"] == 1 and row["url"] == "" and row["api_key"] == "" and row["name"] == "Jen's Radarr", "remove: address and key forgotten, slot and name kept")
    check("radarr2" not in main.CLIENTS and db.row("SELECT count(*) n FROM grabs WHERE instance='radarr2'")["n"] == 1, "remove: leaves the running set, history stays")
    check(db.row("SELECT status FROM probes WHERE grab_id=? AND label='24h'", (gid,))["status"] == "error", "remove: its pending checks are closed")
    check("Jen&#39;s Radarr" not in cl.get("/instances").text and "Jen's Radarr" in store.client_names(), "remove: hidden from the page, name still available for filtering history")
    check(cl.post(f"/webhook/radarr2?token={TOK}", json={"eventType": "Test"}).status_code == 404, "remove: its webhook now answers 404")
    r = post(cl, "/instances/add", app="radarr", name="New one", url="http://good-radarr:7000", api_key="zzz", action="save_anyway")
    check("radarr3" in [x["slot"] for x in db.rows("SELECT slot FROM instances")] and "radarr2" in [x["slot"] for x in db.rows("SELECT slot FROM instances")], "a removed slot is never reused: the next one is radarr3")
    check(cl.post("/instances/radarr2/remove").status_code == 404 and cl.post("/instances/radarr2/toggle").status_code == 404, "removed instance cannot be toggled or removed again")
    # worker status shows up
    worker.STATUS["radarr"] = {"ok": False, "at": store.iso(store.now()), "error": "ConnectError: boom"}
    page = cl.get("/instances").text; check("sync failed" in page and "ConnectError: boom" in page, "page shows a failing sync with its reason")

# ---------------------------------------------------------------- the client set matches the database after a restart
check(sorted(i["slot"] for i in settings.instances()) == ["radarr", "radarr3", "sonarr"], "after all that, the stored instances are radarr, radarr3, sonarr")
print(f"\n{sum(ok)}/{len(ok)} checks passed"); sys.exit(0 if all(ok) else 1)
