"""A download that failed is not searched for again: its checks that have not run yet are skipped."""
import os, sys, tempfile
ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
sys.path.insert(0, ROOT)
os.environ["DATA_DIR"] = tempfile.mkdtemp()
ok = []
def check(c, msg):
    ok.append(bool(c)); print(("PASS " if c else "FAIL ") + msg)
from datetime import timedelta
from urllib.parse import urlencode
from app import config as cfg, db, main, store
from fastapi.testclient import TestClient

cfg.OFFSETS = [("5m", 300), ("24h", 86400)]
ago = lambda minutes: store.iso(store.now() - timedelta(minutes=minutes))
status = lambda gid: {r["label"]: r["status"] for r in db.rows("SELECT label,status FROM probes WHERE grab_id=?", (gid,))}

class Fake:
    """A Sonarr whose history holds the given events."""
    app, name = "sonarr", "sonarr"
    def __init__(self, events): self.events = events
    def history(self, page): return {"records": self.events if page == 1 else [], "pageSize": 200, "totalRecords": len(self.events)}
def grabbed(n, minutes_ago, did): return {"eventType": "grabbed", "date": ago(minutes_ago), "downloadId": did, "sourceTitle": f"Rel.{n}", "episodeId": n,
                                         "series": {"title": f"Show {n}"}, "episode": {"seasonNumber": 1, "episodeNumber": n}, "data": {"indexer": "IdxA"}}
def failed(minutes_ago, did): return {"eventType": "downloadFailed", "date": ago(minutes_ago), "downloadId": did}
def imported(minutes_ago, did): return {"eventType": "downloadFolderImported", "date": ago(minutes_ago), "downloadId": did}
gid_of = lambda did: db.row("SELECT id FROM grabs WHERE download_id=?", (did,))["id"]

with TestClient(main.app, follow_redirects=False) as cl:
    cl.post("/setup", content=urlencode({"password": "longenough1", "again": "longenough1"}), headers={"content-type": "application/x-www-form-urlencoded"})
    # ---- a grab, then its failure arrives in a later sync
    store.sync_history(Fake([grabbed(1, 10, "d1"), grabbed(2, 10, "d2")]))
    g1, g2 = gid_of("d1"), gid_of("d2")
    check(status(g1) == {"5m": "scheduled", "24h": "scheduled"}, "a new grab has its checks waiting")
    db.run("UPDATE probes SET status='done', ran_at=? WHERE grab_id=? AND label='5m'", (ago(15), g1))     # the early check already ran
    store.sync_history(Fake([grabbed(1, 10, "d1"), grabbed(2, 10, "d2"), failed(5, "d1"), imported(4, "d2")]))
    check(status(g1) == {"5m": "done", "24h": "skipped"}, "the sync sees the failure: the check that has not run is skipped, the one that ran stays done")
    check(db.row("SELECT error FROM probes WHERE grab_id=? AND label='24h'", (g1,))["error"] == "download failed", "the reason is recorded")
    check(status(g2) == {"5m": "scheduled", "24h": "scheduled"}, "an imported grab keeps all its checks")

    # ---- the worker never picks a skipped check
    due = db.row("SELECT count(*) n FROM probes WHERE grab_id=? AND status='scheduled'", (g1,))["n"]
    check(due == 0, "nothing of a failed grab is waiting to run")

    # ---- already failed when first seen (a backfill)
    store.sync_history(Fake([grabbed(3, 10, "d3"), failed(8, "d3")]))
    g3 = gid_of("d3")
    check(set(status(g3).values()) == {"skipped"}, "a grab that is already failed when first seen has all its checks skipped")

    # ---- running it again changes nothing
    check(store.reconcile_probes() == (0, 0), "reconciling again changes nothing")

    # ---- a running or finished check is never touched
    db.run("UPDATE probes SET status='running' WHERE grab_id=? AND label='5m'", (g2,))
    db.run("UPDATE grabs SET outcome='failed' WHERE id=?", (g2,))
    store.reconcile_probes()
    check(status(g2) == {"5m": "running", "24h": "skipped"}, "a check that is already running is left alone")
    db.run("UPDATE probes SET status='scheduled' WHERE grab_id=? AND label='5m'", (g2,))

    # ---- the outcome changes back: the checks wait again
    db.run("UPDATE grabs SET outcome='imported' WHERE id=?", (g2,))
    store.reconcile_probes()
    check(status(g2) == {"5m": "scheduled", "24h": "scheduled"} and db.row("SELECT error FROM probes WHERE grab_id=? AND label='24h'", (g2,))["error"] is None,
          "a grab that is no longer failed gets its skipped checks back")
    check(set(status(g3).values()) == {"skipped"}, "...and the still-failed grab keeps them skipped")

    # ---- the grab page
    t = cl.get(f"/grabs/{g1}").text
    check("Skipped: the download failed, so this check was not run." in t and "<span>skipped</span>" in t, "grab page: says the check was skipped because the download failed")
    t = cl.get(f"/grabs/{g2}").text
    check("Skipped" not in t and "Not run yet" in t, "grab page: an imported grab shows its waiting checks as before")

    # ---- the numbers do not change
    from app import analysis
    r = analysis.build_report(90, "all", "all")["indexers"][0]
    check(r["grabs"] == 3 and r["failed"] == 2, "history columns still count both failed grabs (d1 and d3)")
print(f"\n{sum(ok)}/{len(ok)} checks passed"); sys.exit(0 if all(ok) else 1)
