"""Confirm removal (Indexers page): an indexer removed on purpose settles at once instead of after 3 days, nothing is
deleted, and it is tracked again if it comes back. Also the Sync now / Sync all buttons on the Instances page."""
import os, sys, tempfile
from datetime import timedelta
ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
sys.path.insert(0, ROOT)
os.environ["DATA_DIR"] = tempfile.mkdtemp()
ok = []
def check(c, msg):
    ok.append(bool(c)); print(("PASS " if c else "FAIL ") + msg)
from urllib.parse import urlencode
from app import config as cfg, db, indexers, lineup, main, store, worker
from fastapi.testclient import TestClient

FORM = {"content-type": "application/x-www-form-urlencoded"}
def post(cl, path, **kw): return cl.post(path, content=urlencode(kw), headers=FORM)
cfg.OFFSETS = [("5m", 300), ("24h", 86400)]
def entry(i, name): return {"id": i, "name": name, "enableRss": True, "enableAutomaticSearch": True, "enableInteractiveSearch": True}

class Fake:
    app, name = "sonarr", "sonarr"
    def __init__(self): self.list = []
    def indexers(self): return self.list
    def health(self): return []
    def releases(self, media_id):
        return [{"guid": f"{it['name']}{media_id}", "indexer": it["name"], "title": f"Rel.{media_id}", "qualityWeight": 20,
                 "customFormatScore": 100, "rejections": []} for it in self.list]
n = [0]
def new_check(c):
    n[0] += 1
    gid = db.run("INSERT INTO grabs(source,instance,media_id,media_title,download_id,release_title,indexer,cf_score,grabbed_at,outcome,kind) "
                 "VALUES('sonarr','sonarr',?,?,?,?,'A',100,?,'imported','single')", (n[0], f"Show {n[0]}", f"d{n[0]}", f"Rel.{n[0]}", store.iso(store.now()))).lastrowid
    pid = db.run("INSERT INTO probes(grab_id,label,due_at) VALUES(?, '24h', ?)", (gid, store.iso(store.now()))).lastrowid
    p = {"id": pid, "label": "24h", "attempts": 0, "media_id": n[0]}
    store.run_probe(c, p)
    return gid, p
def flag(p): return (lineup.check_flags([p["id"]]).get(p["id"]) or {}).get("flag")

with TestClient(main.app, follow_redirects=False) as cl:
    worker.stop.set()
    if worker.THREAD: worker.THREAD.join(15)
    post(cl, "/setup", password="longenough1", again="longenough1")
    db.run("INSERT OR REPLACE INTO instances(slot,app,name,url,api_key,enabled) VALUES('sonarr','sonarr','TV','http://x','k',1)")
    c = Fake(); main.CLIENTS["sonarr"] = c
    c.list = [entry(1, "A"), entry(2, "Gone"), entry(3, "Off")]
    g1, p1 = new_check(c)                                   # Gone has history
    c.list = [entry(1, "A"), {**entry(3, "Off"), "enableInteractiveSearch": False}]
    g2, p2 = new_check(c)
    check(flag(p2) == "waiting" and g2 in lineup.grab_ids("waiting"), "Gone deleted, Off disabled: the next check waits to settle")
    page = cl.get("/indexers").text
    check(page.count("Confirm removal</button>") == 2, "the Indexers page offers Confirm removal on the removed and the disabled row")

    # ---- confirm Gone
    r = post(cl, "/indexers/confirm-removal", name="Gone")
    check(r.status_code == 303 and r.headers["location"] == "/indexers", "confirming returns to the Indexers page")
    act = indexers.activity()
    check(act["Gone"]["hidden"] and act["Gone"]["confirmed"] and act["Gone"]["state"] == "removed", "a confirmed removal is hidden at once")
    fl = lineup.check_flags([p2["id"]])[p2["id"]]
    check("Gone" not in fl["missing"] and fl["missing"] == ["Off"], "its waiting checks no longer wait for it (Off still does)")
    g3, p3 = new_check(c)
    check("Gone" not in {r["name"] for r in db.rows("SELECT name FROM probe_lineup WHERE probe_id=?", (p3["id"],))}, "new checks do not list it as missing")
    post(cl, "/indexers/confirm-removal", name="Off")
    check(flag(p2) is None and g2 not in lineup.grab_ids("waiting") and flag(p3) is None, "with both confirmed, the checks are settled, unflagged")
    check(db.row("SELECT count(*) n FROM grabs")["n"] == 3 and db.row("SELECT count(*) n FROM candidates WHERE indexer='Gone'")["n"] == 1
          and db.row("SELECT count(*) n FROM probe_lineup WHERE name='Gone'")["n"] >= 2, "nothing is deleted: grabs, check results and stored lists stay")
    page = cl.get("/indexers").text
    check("Confirm removal</button>" not in page and "2 indexers that are removed or disabled" in page, "the rows are hidden; the note counts them")
    page = cl.get("/?show=inactive").text
    check(page.count("Undo confirm</button>") == 2, "the hidden list offers Undo")
    check(not indexers.confirm_removal("A") and "A" not in indexers.confirmed_removals(), "an active indexer cannot be confirmed as removed")

    # ---- undo, then confirm again, then it comes back
    r = post(cl, "/indexers/undo-removal", name="Off", back="/?show=inactive")
    check(r.status_code == 303 and r.headers["location"] == "/?show=inactive" and "Off" not in indexers.confirmed_removals(), "Undo goes back to normal tracking")
    check(flag(p2) == "waiting", "and its checks wait again")
    check(post(cl, "/indexers/undo-removal", name="Off", back="https://evil.example/").headers["location"] == "/indexers", "the return address must be the Indexers page")
    c.list = [entry(1, "A"), entry(2, "Gone"), {**entry(3, "Off"), "enableInteractiveSearch": False}]
    indexers.sync_names("sonarr", c.list)
    check("Gone" not in indexers.confirmed_removals() and indexers.activity()["Gone"]["state"] == "active", "a confirmed removal that comes back is tracked as active again")
    check("Gone" not in lineup.check_flags([p2["id"]])[p2["id"]]["returned"] and not db.row("SELECT 1 FROM probe_lineup WHERE name='Gone' AND returned_at IS NOT NULL"), "the checks it was away from are not flagged incomplete")
    c.list = [entry(1, "A"), entry(2, "Gone"), entry(3, "Off")]
    indexers.sync_names("sonarr", c.list)
    check(flag(p2) == "incomplete", "an unconfirmed indexer coming back still flags its checks, as before")

    # ---- Sync now / Sync all
    worker.SYNC_NOW.clear(); worker.SYNC_SLOTS.clear(); worker.WAKE.clear()
    page = cl.get("/instances").text
    check("Sync all</span>" in page and 'name="slot" value="sonarr"' in page, "the Instances page has Sync all and a Sync now per instance")
    r = post(cl, "/instances/sync", slot="sonarr")
    check(r.status_code == 303 and "sonarr" in worker.SYNC_SLOTS and worker.WAKE.is_set() and not worker.SYNC_NOW.is_set(), "Sync now asks for that instance only, at once")
    page = cl.get(r.headers["location"]).text
    check("Syncing “TV” now" in page and "syncing now" in page, "the page says it is syncing")
    worker.SYNC_SLOTS.clear(); worker.WAKE.clear()
    r = post(cl, "/instances/sync")
    check(r.status_code == 303 and worker.SYNC_NOW.is_set() and "Syncing all instances" in cl.get(r.headers["location"]).text, "Sync all asks for every instance")
    check(post(cl, "/instances/sync", slot="nothere").status_code == 404, "an unknown instance is a 404")
    worker.SYNC_NOW.clear(); worker.WAKE.clear()
    worker.request_sync()
    check(worker.SYNC_NOW.is_set() and not worker.WAKE.is_set(), "a change of instances still waits for the worker's next pass")

print(f"{sum(ok)}/{len(ok)} checks passed"); sys.exit(0 if all(ok) else 1)
