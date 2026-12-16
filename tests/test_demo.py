"""Demo mode (DEMO_MODE=1): sample data, read-only, no login, nothing outside, and it can never run on real data."""
import re, os, sys, tempfile, subprocess, time, socket, glob, hashlib, sqlite3, json
ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
sys.path.insert(0, ROOT)
ok = []
def check(c, msg):
    ok.append(bool(c)); print(("PASS " if c else "FAIL ") + msg)
import httpx
os.environ["DATA_DIR"] = tempfile.mkdtemp()
from app import demo, db, config as cfg, arr, worker

def sha(p): return hashlib.sha256(open(p, "rb").read()).hexdigest()
def free_port():
    s = socket.socket(); s.bind(("127.0.0.1", 0)); p = s.getsockname()[1]; s.close(); return p
def start(data_dir, extra=None):
    port = free_port(); log = tempfile.NamedTemporaryFile("w+", suffix=".log", delete=False)
    env = {k: v for k, v in os.environ.items() if not k.endswith("_API_KEY")}
    env.update({"DATA_DIR": data_dir, "DEMO_MODE": "1", **(extra or {})})
    p = subprocess.Popen([sys.executable, "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", str(port)],
                         cwd=ROOT, env=env, stdout=log, stderr=subprocess.STDOUT)
    return p, port, log
def wait_up(p, port):
    for _ in range(60):
        if p.poll() is not None: return False
        try: httpx.get(f"http://127.0.0.1:{port}/health"); return True
        except Exception: time.sleep(0.25)
    return False

# ---------- it refuses to run next to real data or credentials (in-process)
cfg.DATA_DIR = d = tempfile.mkdtemp(); p = os.path.join(d, "indexwatch.db")
db.init(); db._conn.execute("INSERT INTO settings(k,v) VALUES('password_hash','x')"); db._conn.commit(); db._conn.close()
before, names = sha(p), sorted(os.listdir(d))
try: demo.prepare(); refused = False
except demo.DemoRefused as e: refused = True; msg = str(e)
check(refused and "real IndexWatch database" in msg, "a real database in the data folder makes demo mode refuse")
check(sha(p) == before and sorted(os.listdir(d)) == names, "...and the real database is left exactly as it was (not changed, moved or deleted)")

cfg.DATA_DIR = d = tempfile.mkdtemp(); p = os.path.join(d, "indexwatch.db"); open(p, "wb").write(b"garbage" * 200); before = sha(p)
try: demo.prepare(); refused = False
except demo.DemoRefused: refused = True
check(refused and sha(p) == before, "an unreadable file is refused and left alone")

cfg.DATA_DIR = d = tempfile.mkdtemp()
os.environ["RADARR_API_KEY"] = "abc"
try: demo.prepare(); refused = False
except demo.DemoRefused as e: refused = True; msg = str(e)
finally: del os.environ["RADARR_API_KEY"]
check(refused and "credentials" in msg, "Radarr/Sonarr credentials in the environment make demo mode refuse")

cfg.DATA_DIR = d = tempfile.mkdtemp(); p = os.path.join(d, "indexwatch.db"); open(p, "wb").close()
demo.prepare(); check(not os.path.exists(p), "an empty file is cleared, nothing else")
db.init(); demo.seed(); n1 = db.row("SELECT count(*) n FROM grabs")["n"]; db._conn.close()
demo.prepare(); check(not glob.glob(os.path.join(d, "indexwatch.db*")), "a previous demo database is removed on start (a reset)")
db.init(); demo.seed(); demo.seed()
n2 = db.row("SELECT count(*) n FROM grabs")["n"]
check(n1 == n2 and n1 > 100, f"seeding twice does not duplicate anything ({n2} sample grabs)")
check(db.row("SELECT v FROM kv WHERE k='demo_database'")["v"] == "1", "the database is marked as a demo one")
check(db.row("SELECT count(*) n FROM probes WHERE status='scheduled' AND due_at<=?", (demo.store.iso(demo.store.now()),))["n"] == 0,
      "no check is 'scheduled' in the past")
check(not any(r["indexer"] and r["indexer"].lower().startswith("indexer ") for r in db.rows("SELECT DISTINCT indexer FROM grabs")),
      "indexer names are invented and not generic")
from app import analysis
rep = analysis.build_report(90, "all", "all")
drops = sorted(r["indexer"] for r in rep["indexers"] if r["verdict"] == "Drop candidate")
check(len(drops) == 2, f"0.8.2: the sample data has two Drop candidates ({', '.join(drops)})")
red = analysis.redundancy(drop=drops, kept=[], days=90, source="all", instance="all")["custom"]
check(red["affected"] > 0, "0.8.2: dropping both Drop candidates together loses some grabs (joint redundancy)")
empty = db.row("SELECT count(*) n FROM probes p JOIN grabs g ON g.id=p.grab_id WHERE p.status='done' AND g.kind='single' "
               "AND NOT EXISTS (SELECT 1 FROM candidates c WHERE c.probe_id=p.id AND c.indexer=g.indexer)")["n"]
check(empty == 0, "0.8.2: in the sample data the indexer that supplied a grab never returns nothing (no 'returned nothing' notes)")
flips = db.rows("SELECT p.id FROM probes p JOIN candidates c ON c.probe_id=p.id WHERE p.label='24h' AND c.quality='Remux-2160p'")
check(len(flips) > 0, "0.8.2: some grabs are won by another indexer at the final check, with a better release")
check(db.row("SELECT v FROM settings WHERE k='pricing_on'")["v"] == "1" and db.row("SELECT count(*) n FROM indexer_prefs")["n"] == len(demo.PRICES),
      "pricing is on in the demo, with an invented price for every indexer")
check(db.row("SELECT count(*) n FROM indexer_prefs WHERE lifetime=1")["n"] == 1 and db.row("SELECT count(*) n FROM indexer_prefs WHERE ends IS NOT NULL")["n"] == 1,
      "...one of them Lifetime and one ending soon")
check(not set(drops) & {r["name"] for r in db.rows("SELECT name FROM indexer_prefs WHERE lifetime=1")}, "...and no Drop candidate is Lifetime")
old = db.row("SELECT count(*) n FROM grabs WHERE grabbed_at < ?", (demo.store.iso(demo.store.now() - demo.timedelta(days=365)),))["n"]
check(old > 0 and len(analysis.select_grabs(3650)) > len(analysis.select_grabs(365)) > len(analysis.select_grabs(90)), f"the history goes back over a year, so the longer windows differ ({old} grabs older than 365 days)")
check(db.row("SELECT count(*) n FROM grabs WHERE outcome='removed'")["n"] > 0 and db.row("SELECT count(*) n FROM grabs WHERE excluded=1")["n"] == 2,
      "some grabs were removed from the queue, and two are excluded from the statistics")
check(len(json.loads(db.row("SELECT v FROM settings WHERE k='grab_views'")["v"])) == 3, "the Grabs page has three saved views")
db._conn.close()

# ---------- outside connections are impossible (defence in depth)
cfg.DEMO = True
try:
    r = arr.test_connection("radarr", "http://127.0.0.1:1", "k"); t1 = (not r["ok"]) and "turned off" in r["message"]
    try: arr.Arr("radarr", "radarr", "http://127.0.0.1:1", "k"); t2 = False
    except RuntimeError: t2 = True
    worker.start({}); t3 = True       # returns at once, starts no thread
finally:
    cfg.DEMO = False
check(t1, "the connection test does nothing in demo mode"); check(t2, "no Radarr/Sonarr client can be created in demo mode")

# ---------- the server: real requests
d = tempfile.mkdtemp(); proc, port, log = start(d); B = f"http://127.0.0.1:{port}"
try:
    check(wait_up(proc, port), "the demo server starts on an empty data folder")
    c = httpx.Client(base_url=B, follow_redirects=False, timeout=20)
    for path in ("/", "/grabs", "/grabs/1", "/redundancy", "/instances", "/settings", "/api/report.json", "/api/redundancy.json?drop=Harborline", "/health"):
        check(c.get(path).status_code == 200, f"GET {path} works without logging in")
    home = c.get("/").text
    check("Sample data only" in home and 'data-demo' in home, "every page carries the demo banner")
    check("Some features are hidden in the demo" in home, "0.8.1: the banner says some features are hidden")
    check('href="/export"' not in home and 'action="/logout"' not in home and "/wizard" not in home, "no Export, Log out or setup-guide links")
    check("Lighthouse NZB" in home and "Drop candidate" in home and "Keep" in home, "the sample data shows both Keep and Drop candidate verdicts")
    for path in ("/login", "/setup", "/wizard", "/wizard/stack", "/export"):
        r = c.get(path); check(r.status_code == 303 and r.headers["location"].endswith("/"), f"GET {path} just goes back to the demo")
    for path in ("/export/all.zip", "/export/grabs.csv", "/export/dictionary.txt"):
        check(c.get(path).status_code == 404, f"GET {path} is closed")
    h = c.get("/").headers
    check("frame-ancestors 'none'" in h.get("content-security-policy", "") and h.get("x-frame-options") == "DENY" and h.get("x-content-type-options") == "nosniff",
          "security headers are set (CSP, no framing, no sniffing)")

    token = c.get("/settings").text
    check("sec-updates" not in token and "Update" not in re.sub(r"<[^>]+>", " ", token).replace("Updates", "") and 'id="update-banner"' not in c.get("/").text,
          "demo: no Updates section on the Settings page, no update banner")
    check("Merge" not in c.get("/").text.replace("Merge requests", "") and "Merged names" not in c.get("/").text, "demo: no merge note or merged-names list on the Indexers page")
    check(c.get("/indexers/merge?old=x", follow_redirects=False).status_code == 303 and c.get("/indexers/merge?old=x", follow_redirects=False).headers["location"] == "/", "demo: the merge page is closed")
    t = c.get("/grabs").text
    check('class="vmenu"' in t and "Failed downloads" in t and 'action="/grabs/views' not in t, "demo: the saved views are listed, without Save, Rename or Delete")
    t = c.get("/indexers?days=30").text
    check('class="view-acts"' in t and 'form="view-save"' not in t and 'action="/view/default"' not in t, "demo: Reset filters shows, Save as default does not")
    check("Cost per decisive" in c.get("/").text and ">all time</option>" in c.get("/").text, "demo: the Cost column and the All time window show")
    snap = lambda: (c.get("/api/report.json").text, c.get("/settings").text, c.get("/instances").text, c.get("/grabs").text)
    s0 = snap()
    posts = [("/settings", {"tz": "Europe/Paris", "section": "display"}), ("/settings/defaults", {}), ("/settings/token", {}),
             ("/instances/add", {"app": "radarr", "name": "x", "url": "http://10.0.0.1:7878", "api_key": "k"}),
             ("/instances/radarr/test", {}), ("/instances/radarr/edit", {"name": "hacked"}), ("/instances/radarr/toggle", {}),
             ("/instances/radarr/remove", {}), ("/logout", {}), ("/login", {"password": "x"}), ("/setup", {"password": "longenough1", "again": "longenough1"}),
             ("/settings/update-check", {}), ("/wizard/webhooks", {}), ("/wizard/timezone", {"tz": "UTC"}),
             ("/indexers/merge", {"old": "a", "to": "b", "confirm": "1"}), ("/indexers/hint/dismiss", {"id": "1"}), ("/indexers/alias/forget", {"old": "a"}),
             ("/settings/pricing", {"pricing_on": "1", "name_0": "Harborline", "paid_0": "10", "months_0": "12"}),
             ("/settings/limits", {"name_0": "Harborline", "limit_0": "1"}), ("/grabs/exclude-flagged", {}), ("/grabs/1/recheck", {}), ("/grabs/1/recheck", {"label": "5m"}), ("/grabs/1/review", {"label": "24h", "reviewed": "1"}),
             ("/indexers/confirm-removal", {"name": "Harborline"}), ("/indexers/undo-removal", {"name": "Harborline"}), ("/instances/sync", {}),
             ("/view/default", {"days": "30", "source": "all", "instance": "all"}), ("/grabs/views", {"name": "x", "query": "q=x"}),
             ("/grabs/views/1/rename", {"name": "x"}), ("/grabs/views/1/delete", {})]
    check("Sync all" not in c.get("/instances").text and "Sync now" not in c.get("/instances").text and "Confirm removal" not in c.get("/?show=inactive").text,
          "demo: no Sync or Confirm removal buttons")
    for path, data in posts:
        r = c.post(path, data=data); check(r.status_code == 403, f"POST {path} is refused (403)")
    check(c.post("/settings", data={"tz": "Europe/Paris"}).headers.get("content-type", "").startswith("text/html") and "read-only demo" in c.post("/settings").text,
          "a refused form says why, in a normal page")
    for m in ("put", "delete", "patch"):
        check(getattr(c, m)("/settings").status_code == 403, f"{m.upper()} is refused")
    check(snap() == s0, "after all those attempts nothing changed: same data, settings and instances")

    tok = ""
    import re
    m = re.search(r"token=([A-Za-z0-9_\-]{10,})", c.get("/instances").text)
    tok = m.group(1) if m else "x"
    n_before = c.get("/grabs").text.count("<tr")
    for u in (f"/webhook/radarr?token={tok}", "/webhook/radarr/Radarr (Movies)?token=" + tok):
        r = c.post(u, json={"eventType": "Grab", "movie": {"id": 1, "title": "x"}, "release": {"indexer": "Evil"}}); check(r.status_code == 404, "a webhook is refused even with the right token")
    check(c.get("/grabs").text.count("<tr") == n_before and "Evil" not in c.get("/api/report.json").text, "...and nothing was recorded")
    allpages = " ".join(c.get(x).text for x in ("/", "/grabs", "/instances", "/settings", "/api/report.json"))
    check("demo-not-a-real-key" not in allpages, "even the fake API key is never shown")
    log.seek(0); lg = log.read()
    check("Traceback" not in lg and "DEMO MODE" in lg, "the log says demo mode and has no errors")
finally:
    proc.terminate(); proc.wait(10)

# ---------- a demo that was killed hard (marker may only be in the -wal file) restarts cleanly on the same folder
d = tempfile.mkdtemp(); proc, port, log = start(d)
try:
    up = wait_up(proc, port); proc.kill(); proc.wait(10)
    proc2, port2, log2 = start(d)
    try:
        check(up and wait_up(proc2, port2) and httpx.get(f"http://127.0.0.1:{port2}/").status_code == 200, "a demo killed without a clean stop restarts on the same folder")
    finally:
        proc2.terminate(); proc2.wait(10)
finally:
    if proc.poll() is None: proc.kill()

# ---------- the server will not start next to a real database
d = tempfile.mkdtemp(); cfg.DATA_DIR = d; db.init(); db._conn.execute("INSERT INTO settings(k,v) VALUES('password_hash','x')"); db._conn.commit(); db._conn.close()
p = os.path.join(d, "indexwatch.db"); before, names = sha(p), sorted(os.listdir(d))
proc, port, log = start(d)
try:
    up = wait_up(proc, port); proc.wait(15)
    log.seek(0); lg = log.read()
    check(not up and proc.returncode not in (0, None), "the server exits instead of starting on a real database")
    check("real IndexWatch database" in lg and sha(p) == before and sorted(os.listdir(d)) == names, "...with a clear message, and the database untouched")
finally:
    if proc.poll() is None: proc.kill()

print(f"{sum(ok)}/{len(ok)} checks passed"); sys.exit(0 if all(ok) else 1)
