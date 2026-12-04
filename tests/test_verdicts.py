"""Minimum decisive grabs for Keep (Marginal), the dev build label, and /health."""
import os, re, sys, tempfile
from datetime import timedelta
ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
sys.path.insert(0, ROOT)
os.environ["DATA_DIR"] = tempfile.mkdtemp()
ok = []
def check(c, msg):
    ok.append(bool(c)); print(("PASS " if c else "FAIL ") + msg)
from urllib.parse import urlencode
from app import analysis, config as cfg, db, main, settings, store, worker
from fastapi.testclient import TestClient

FORM = {"content-type": "application/x-www-form-urlencoded"}
def post(cl, path, **kw): return cl.post(path, content=urlencode(kw), headers=FORM)
when = store.iso(store.now() - timedelta(days=2))
k = [0]
def grab(offers):
    k[0] += 1
    gid = db.run("INSERT INTO grabs(source,instance,media_id,media_title,indexer,grabbed_at,outcome) VALUES('radarr','radarr',?,?,?,?,'imported')",
                 (k[0], f"M{k[0]}", max(offers, key=offers.get), when)).lastrowid
    pid = db.run("INSERT INTO probes(grab_id,label,due_at,ran_at,status) VALUES(?, '24h',?,?, 'done')", (gid, when, when)).lastrowid
    for ix, sc in offers.items():
        db.run("INSERT INTO candidates(probe_id,indexer,title,quality,quality_weight,cf_score,rejections,is_pack) VALUES(?,?,?,?,?,?,?,0)",
               (pid, ix, "t", "WEBDL-1080p", 20, sc, "[]"))

# ---- version label
saved = cfg.VERSION
cfg.VERSION = "dev"
check(cfg.display_version() == f"{cfg.RELEASE} (dev build)", "a build without a tag shows the source's release number as a dev build")
cfg.VERSION = "0.7.0"
check(cfg.display_version() == "0.7.0", "a tagged build shows its tag")
cfg.VERSION = saved
top = re.search(r"^## \[(\d+\.\d+\.\d+)\]", open(os.path.join(ROOT, "CHANGELOG.md"), encoding="utf-8").read(), re.M).group(1)
check(top == cfg.RELEASE, f"config.RELEASE ({cfg.RELEASE}) matches the newest CHANGELOG heading ({top}): bump both at a release")

with TestClient(main.app, follow_redirects=False) as cl:
    post(cl, "/setup", password="longenough1", again="longenough1")
    db.run("INSERT OR REPLACE INTO instances(slot,app,name,url,api_key,enabled) VALUES('radarr','radarr','Movies','http://x','k',1)")
    main.CLIENTS["radarr"] = object()
    check("(dev build)</footer>" in cl.get("/").text, "the footer says dev build on a local build")

    # ---- /health
    r = cl.get("/health"); h = r.json()
    check(r.status_code == 200 and h["ok"] is True and h["database"] == "ok" and h["worker"] == "running" and "last_sync" in h,
          f"/health reports the database, the worker and the last sync: {h}")
    check(set(h) == {"ok", "database", "worker", "last_sync", "instances_failing"}, "/health names no instances or indexers")
    real = worker.THREAD
    class Dead:
        def is_alive(self): return False
    worker.THREAD = Dead()
    r = cl.get("/health")
    check(r.status_code == 503 and r.json()["worker"] == "dead" and r.json()["ok"] is False, "a worker that died: 503, so Docker marks the container unhealthy")
    worker.THREAD = real
    keep = db._conn
    class Broken:
        def execute(self, *a): raise db.sqlite3.OperationalError("disk I/O error")
    db._conn = Broken()
    r = cl.get("/health")
    check(r.status_code == 503 and r.json()["database"] == "error", "a database that cannot be read: 503")
    db._conn = keep
    check(cl.get("/health").status_code == 200, "healthy again afterwards")

    # ---- verdicts: default 1 is exactly the old rule
    cfg.MIN_SAMPLE = 1
    for _ in range(5): grab({"Strong": 500, "Weak": 100, "Never": 100})
    grab({"Weak": 500, "Strong": 100, "Never": 100})
    v = {i["indexer"]: i["verdict"] for i in analysis.build_report(90)["indexers"]}
    check(settings.get("min_decisive", "1") == "1" and cfg.MIN_DECISIVE == 1, "the default is 1")
    check(v == {"Strong": "Keep", "Weak": "Keep", "Never": "Drop candidate"}, f"with 1, one decisive grab is Keep, as before: {v}")
    check("Marginal" not in cl.get("/").text.split("window.TIPS")[0], "no Marginal anywhere with the default")

    # ---- raised to 3
    s = cl.get("/settings").text
    check('name="min_decisive"' in s and "Minimum decisive grabs for Keep" in s, "the Checks section has the setting")
    r = post(cl, "/settings", section="checks", early_check="5m", final_check="24h", min_sample="1", min_decisive="0")
    check(r.status_code == 400 and settings.get("min_decisive", "1") == "1", "0 is refused")
    r = post(cl, "/settings", section="checks", early_check="5m", final_check="24h", min_sample="1", min_decisive="3")
    check(r.status_code == 303 and cfg.MIN_DECISIVE == 3, "3 is saved and in effect")
    v = {i["indexer"]: i["verdict"] for i in analysis.build_report(90)["indexers"]}
    check(v == {"Strong": "Keep", "Weak": "Marginal", "Never": "Drop candidate"}, f"decisive once with 3 required: Marginal, never a Drop candidate: {v}")
    page = cl.get("/").text
    check('class="pill warn"' in page and "<span>Marginal</span>" in page, "the Indexers page shows Marginal")
    check("Marginal: decisive, but fewer than 3 times" in page, "the verdict tooltip explains it")
    post(cl, "/settings/defaults", confirm_offsets="1")
    check(cfg.MIN_DECISIVE == 1, "Restore defaults puts it back to 1")

print(f"{sum(ok)}/{len(ok)} checks passed")
sys.exit(0 if all(ok) else 1)
