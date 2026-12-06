"""Login, first-run setup and the one-time import of the environment into the database."""
import json, os, subprocess, sys, tempfile, time
ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
ok = []
def check(c, msg):
    ok.append(bool(c)); print(("PASS " if c else "FAIL ") + msg)

def run(env, code):
    """Run code in a fresh interpreter: DATA_DIR and the environment are read at import time."""
    e = {k: v for k, v in os.environ.items() if not k.startswith(("RADARR", "SONARR", "WEBHOOK", "PROBE", "SYNC", "BACKFILL", "MIN_SAMPLE", "IGNORABLE", "TZ", "DATA_DIR"))}
    e.update(env)
    o = subprocess.run([sys.executable, "-I", "-c", "import sys; sys.path.insert(0, %r)\n%s" % (ROOT, code)], env=e, capture_output=True, text=True)
    assert o.returncode == 0, o.stderr[-800:]
    return json.loads(o.stdout.strip().splitlines()[-1])

# ---------------------------------------------------------------- passwords and sessions
d = tempfile.mkdtemp()
r = run({"DATA_DIR": d}, """
import json
from app import db, auth
db.init()
h = auth.hash_password("correct horse")
out = {"verify_ok": auth.verify_password("correct horse", h), "verify_bad": auth.verify_password("wrong", h),
       "salted": auth.hash_password("correct horse") != h, "garbage": auth.verify_password("x", "nonsense"),
       "no_pw": auth.has_password()}
auth.set_password("correct horse")
c = auth.make_session()
out.update(has=auth.has_password(), good=auth.valid_session(c), tampered=auth.valid_session(c[:-2] + "00"),
           expired=auth.valid_session(auth.make_session(now=1000), now=2000 + 31 * 86400 + 1) , empty=auth.valid_session(""),
           check_ok=auth.check_password("correct horse"), check_bad=auth.check_password("nope"))
auth.set_password("another password")
out["old_session_dead_after_change"] = not auth.valid_session(c)
auth.record_failure(now=100)
out["lock_after_1"] = auth.locked_for(now=100)
for _ in range(4): auth.record_failure(now=100)
out["lock_after_5"] = auth.locked_for(now=100); out["lock_gone"] = auth.locked_for(now=200)
auth.record_success(); out["unlocked"] = auth.locked_for()
out["next"] = [auth.safe_next(x) for x in ("/grabs?x=1", "//evil.com", "https://evil.com", "/\\\\evil", "", None)]
print(json.dumps(out))""")
check(r["verify_ok"] and not r["verify_bad"] and r["salted"] and not r["garbage"], "password hashing: correct/incorrect, salted, garbage hash rejected")
check(not r["no_pw"] and r["has"], "has_password false until one is set")
check(r["good"] and not r["tampered"] and not r["expired"] and not r["empty"], "session cookie: valid, tamper rejected, expiry honoured")
check(r["check_ok"] and not r["check_bad"], "check_password")
check(r["old_session_dead_after_change"], "changing the password signs everyone out")
check(r["lock_after_1"] == 0 and r["lock_after_5"] == 30 and r["lock_gone"] == 0 and r["unlocked"] == 0, f"lockout: none after 1 miss, 30s after 5, clears with time/success: {r['lock_after_1']},{r['lock_after_5']}")
check(r["next"] == ["/grabs?x=1", "/", "/", "/", "/", "/"], f"login redirect stays on this site: {r['next']}")

# ---------------------------------------------------------------- one-time import of an existing environment setup
d = tempfile.mkdtemp()
env = {"DATA_DIR": d, "RADARR_API_KEY": "rk", "RADARR_URL": "http://r:7878", "RADARR_NAME": "Client A",
       "SONARR2_API_KEY": "sk", "SONARR2_URL": "http://s2:8989", "SONARR2_NAME": "Jen's Sonarr", "WEBHOOK_TOKEN": "mytoken",
       "PROBE_OFFSETS": "10m,12h", "MIN_SAMPLE": "40", "TZ": "America/Denver", "BACKFILL_DAYS": "30"}
snap = """
import json, sqlite3, os
from app import db, settings, config as cfg, store
db.init()
note = settings.bootstrap_from_env(); settings.apply()
print(json.dumps({"note": note, "inst": settings.instances(), "token": cfg.WEBHOOK_TOKEN, "offsets": cfg.OFFSETS,
  "min": cfg.MIN_SAMPLE, "backfill": cfg.BACKFILL_DAYS, "tz": store.TZ_NAME, "ver": settings.get("schema_version")}))"""
r1 = run(env, snap)
check(r1["note"] and [i["slot"] for i in r1["inst"]] == ["radarr", "sonarr2"] and r1["inst"][1]["name"] == "Jen's Sonarr" and r1["inst"][0]["key"] == "rk",
      "first start imports instances with their slots, names, URLs and keys")
check(r1["token"] == "mytoken" and r1["offsets"] == [["10m", 600], ["12h", 43200]] and r1["min"] == 40 and r1["backfill"] == 30 and r1["tz"] == "America/Denver",
      f"first start imports token and settings: {r1['token']} {r1['offsets']} {r1['min']} {r1['tz']}")
r2 = run({"DATA_DIR": d, "RADARR_API_KEY": "CHANGED", "MIN_SAMPLE": "5", "TZ": "UTC"}, snap)
check(r2["note"] is None and r2["inst"] == r1["inst"] and r2["min"] == 40 and r2["tz"] == "America/Denver" and r2["token"] == "mytoken",
      "second start ignores the environment: the database is the source of truth")
r3 = run({"DATA_DIR": tempfile.mkdtemp()}, snap)
check(r3["inst"] == [] and len(r3["token"]) >= 16 and r3["offsets"] == [["5m", 300], ["24h", 86400]] and r3["min"] == 30 and r3["tz"] == "UTC",
      "fresh install: no instances, random webhook token, defaults")
r4 = run({"DATA_DIR": tempfile.mkdtemp(), "RADARR_API_KEY": "k"}, snap)
check(r4["token"] == "" and r4["inst"][0]["url"] == "http://radarr:7878", "existing setup with no token keeps it empty so its webhooks keep working; default URL used")

# ---------------------------------------------------------------- an old database (before url/key columns) is upgraded in place, history kept
d = tempfile.mkdtemp()
import sqlite3
c = sqlite3.connect(os.path.join(d, "indexwatch.db"))
c.executescript("""CREATE TABLE grabs (id INTEGER PRIMARY KEY AUTOINCREMENT, source TEXT, instance TEXT, media_id INTEGER, media_title TEXT, download_id TEXT,
 release_title TEXT, indexer TEXT, size INTEGER, quality TEXT, cf_score INTEGER, grabbed_at TEXT, outcome TEXT DEFAULT 'pending', outcome_at TEXT, kind TEXT DEFAULT 'single');
 CREATE TABLE instances (slot TEXT PRIMARY KEY, app TEXT NOT NULL, name TEXT NOT NULL);
 INSERT INTO instances VALUES('radarr','radarr','Old label'); INSERT INTO grabs(source,instance,media_id,grabbed_at) VALUES('radarr','radarr',1,'2026-11-01T00:00:00Z');""")
c.commit(); c.close()
r5 = run({"DATA_DIR": d, "RADARR_API_KEY": "rk", "RADARR_NAME": "New label"}, snap + """
""")
r5b = run({"DATA_DIR": d}, "import json, sqlite3, os\nfrom app import db\ndb.init()\nprint(json.dumps({'grabs': db.row('select count(*) n from grabs')['n'], 'inst': db.rows('select slot,name,url<>\"\" has_url from instances')}))")
check(r5["inst"][0]["name"] == "New label" and r5["ver"] == "9" and r5b["grabs"] == 1 and r5b["inst"] == [{"slot": "radarr", "name": "New label", "has_url": 1}],
      "old database upgraded in place: history kept, instance gains url/key from the environment")

# ---------------------------------------------------------------- HTTP flow (real app, real middleware)
d = tempfile.mkdtemp()
os.environ.update({"DATA_DIR": d, "WEBHOOK_TOKEN": "tok", "RADARR_API_KEY": "rk", "RADARR_URL": "http://127.0.0.1:9"})
sys.path.insert(0, ROOT)
from fastapi.testclient import TestClient
from app import auth, main
with TestClient(main.app, follow_redirects=False) as cl:
    check(cl.get("/health").status_code == 200, "/health is open")
    r = cl.get("/"); check(r.status_code == 303 and r.headers["location"] == "/setup", "no password yet: dashboard redirects to /setup")
    r = cl.get("/grabs/1"); check(r.status_code == 303 and r.headers["location"] == "/setup", "no password yet: every page redirects to /setup")
    r = cl.get("/api/report.json"); check(r.status_code == 401 and "password" in r.json()["error"], "no password yet: JSON endpoints answer 401, not data")
    r = cl.post("/webhook/radarr?token=tok", json={"eventType": "Test"}); check(r.status_code == 200, "webhook works without login (own token)")
    r = cl.post("/webhook/radarr?token=bad", json={}); check(r.status_code == 401, "webhook with a wrong token is refused")
    check(cl.get("/setup").status_code == 200 and "Choose a password" in cl.get("/setup").text, "setup page is shown")
    r = cl.post("/setup", content="password=short&again=short", headers={"content-type": "application/x-www-form-urlencoded"})
    check(r.status_code == 400 and "at least 8" in r.text and not auth.has_password(), "setup: too-short password rejected")
    r = cl.post("/setup", content="password=longenough1&again=different12", headers={"content-type": "application/x-www-form-urlencoded"})
    check(r.status_code == 400 and "do not match" in r.text and not auth.has_password(), "setup: mismatch rejected")
    r = cl.post("/setup", content="password=longenough1&again=longenough1", headers={"content-type": "application/x-www-form-urlencoded"})
    ck = r.headers.get("set-cookie", "")
    check(r.status_code == 303 and auth.has_password() and "iw_session=" in ck and "HttpOnly" in ck and "samesite=lax" in ck.lower(), "setup: password stored, signed in, cookie is HttpOnly + SameSite=Lax")
    check(cl.get("/").status_code == 200 and cl.get("/api/report.json").status_code == 200 and "Log out" in cl.get("/").text, "signed in: pages and JSON work, Log out button shown")
    r = cl.get("/setup"); check(r.status_code == 303 and r.headers["location"] == "/", "setup is closed once a password exists")
    check(cl.get("/openapi.json").status_code in (404, 405), "no public API docs page")
    cl.post("/logout"); cl.cookies.clear()
    r = cl.get("/grabs?x=1"); check(r.status_code == 303 and r.headers["location"] == "/login?next=/grabs%3Fx%3D1", f"signed out: redirected to login keeping the page: {r.headers.get('location')}")
    r = cl.get("/export/all.zip"); check(r.status_code == 401, "signed out: export refused")
    r = cl.get("/static/app.css"); check(r.status_code == 200 and "text/css" in r.headers["content-type"] and "--primary" in r.text, "signed out: stylesheet loads (the login page needs it)")
    r = cl.get("/static/fonts/commissioner-latin-wght-normal.woff2"); check(r.status_code == 200 and len(r.content) > 10000, "signed out: bundled font loads")
    r = cl.get("/static/..%2fmain.py"); check(r.status_code in (404, 400, 303), "static files: cannot climb out of the folder")
    import re
    r = cl.get("/login"); ext = re.findall(r'(?:src|href)=["\']?(?:https?:)?//[^"\'> ]+', r.text)
    check(r.status_code == 200 and not ext and "<symbol" in r.text, f"login page loads nothing from the internet (found {ext})")
    r = cl.get("/grabs", cookies={"iw_session": "9999999999.deadbeef"}); check(r.status_code == 303, "forged cookie refused")
    post = lambda pw, nxt="/": cl.post("/login", content=f"password={pw}&next={nxt}", headers={"content-type": "application/x-www-form-urlencoded"})
    r = post("wrongwrong"); check(r.status_code == 401 and "Wrong password" in r.text, "login: wrong password refused")
    for _ in range(3): post("wrongwrong")
    r = post("wrongwrong"); check(r.status_code == 401, "login: 5th miss")
    r = post("longenough1"); check(r.status_code == 429 and "Try again in" in r.text, "login: locked after 5 misses, even with the right password")
    auth._locked_until = 0; auth._fails = 0
    r = post("longenough1", "/grabs"); check(r.status_code == 303 and r.headers["location"] == "/grabs" and "iw_session=" in r.headers.get("set-cookie", ""), "login: right password signs in and returns to the page")
    r = post("longenough1", "//evil.com"); check(r.headers["location"] == "/", "login: cannot redirect off-site")
    old = cl.cookies.get("iw_session")
    auth.set_password("a brand new one")
    r = cl.get("/", cookies={"iw_session": old}); check(r.status_code in (303, 401) and "iw_session" not in r.headers.get("set-cookie", ""), "old session no longer works after a password change")
print(f"\n{sum(ok)}/{len(ok)} checks passed"); sys.exit(0 if all(ok) else 1)
