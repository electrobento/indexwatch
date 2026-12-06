"""Issue #23: a grab whose download was removed from Radarr/Sonarr's queue by hand (no blocklist, so no history event)
becomes "removed" instead of staying pending forever."""
import os, sys, tempfile
from datetime import timedelta
ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
sys.path.insert(0, ROOT)
os.environ["DATA_DIR"] = tempfile.mkdtemp()
ok = []
def check(c, msg):
    ok.append(bool(c)); print(("PASS " if c else "FAIL ") + msg)
from urllib.parse import urlencode
from app import config as cfg, db, main, store, worker
from fastapi.testclient import TestClient

cfg.OFFSETS = [("5m", 300), ("24h", 86400)]
at = lambda minutes: store.iso(store.now() - timedelta(minutes=minutes))

class Fake:
    app, name = "radarr", "radarr"
    def __init__(self): self.recs, self.q, self.qfail, self.page_size = [], [], False, 200
    def history(self, page): return {"records": self.recs, "pageSize": 200, "totalRecords": len(self.recs)}
    def quality_profiles(self): return []
    def indexers(self): return []
    def queue(self, page, page_size=200):
        if self.qfail: raise RuntimeError("queue down")
        n = self.page_size
        return {"records": [{"downloadId": d} for d in self.q[(page - 1) * n: page * n]], "pageSize": n, "totalRecords": len(self.q)}

def grabbed(dl, minutes, title):
    return {"eventType": "grabbed", "downloadId": dl, "sourceTitle": title, "date": at(minutes), "movieId": 7,
            "data": {"indexer": "A"}, "quality": {"quality": {"name": "WEBDL-1080p"}}, "customFormatScore": 10,
            "movie": {"title": "Movie", "qualityProfileId": 1}}
def outcome(et, dl, minutes): return {"eventType": et, "downloadId": dl, "date": at(minutes), "movieId": 7}
def oc(dl): return db.row("SELECT outcome FROM grabs WHERE download_id=?", (dl,))["outcome"]

with TestClient(main.app, follow_redirects=False) as cl:
    worker.stop.set()
    cl.post("/setup", content=urlencode({"password": "longenough1", "again": "longenough1"}), headers={"content-type": "application/x-www-form-urlencoded"})
    c = Fake()
    c.recs = [grabbed("CANCELLED", 300, "Movie.2020.1080p-A"), grabbed("busy", 300, "Movie.2020.2160p-B"),
              grabbed("fresh", 10, "Movie.2020.720p-C"), grabbed("done", 300, "Movie.2020.1080p-D"),
              outcome("downloadFolderImported", "done", 200)]
    c.q = ["BUSY", "fresh"]          # download ids can differ in case between history and queue
    worker.sync_one(c)
    check(oc("CANCELLED") == "removed", "the report: a pending grab no longer in the queue becomes removed")
    check(oc("busy") == "pending", "still in the queue: stays pending (download ids compared without case)")
    check(oc("fresh") == "pending", "a grab under an hour old is left alone")
    check(oc("done") == "imported", "an imported grab is untouched")
    check(worker.STATUS["radarr"]["ok"], "the sync is reported as fine")

    gid = db.row("SELECT id FROM grabs WHERE download_id='CANCELLED'")["id"]
    page = cl.get(f"/grabs/{gid}").text
    check("<span>Removed</span>" in page, "the grab page shows Removed")
    t = cl.get("/grabs?outcome=removed").text
    check(t.count("<span>Removed</span>") == 1 and "<span>Pending</span>" not in t and '<option value="removed" selected' in t, "the Grabs page can filter on Removed")
    check(db.row("SELECT count(*) n FROM probes WHERE grab_id=? AND status='skipped'", (gid,))["n"] == 0, "its checks still run and count (the indexers did offer it)")

    # it comes back to the queue: pending again; a later import wins
    c.q = ["CANCELLED", "busy"]
    check(store.sync_queue(c) == (0, 1) and oc("CANCELLED") == "pending", "back in the queue: pending again")
    c.q = ["busy"]
    store.sync_queue(c)
    c.recs.append(outcome("downloadFolderImported", "CANCELLED", 5))
    worker.sync_one(c)
    check(oc("CANCELLED") == "imported", "an import that history reports later always wins")

    # an unreadable queue changes nothing, and does not fail the sync
    c.recs.append(grabbed("gone", 300, "Movie.2020.SD-E"))
    c.qfail = True
    worker.sync_one(c)
    check(oc("gone") == "pending" and worker.STATUS["radarr"]["ok"], "queue not readable: nothing changes, the sync still counts as fine")
    c.qfail = False

    # paging: every page is read before deciding
    c.page_size, c.q = 2, ["x1", "x2", "x3", "busy", "GONE"]
    store.sync_queue(c)
    check(oc("gone") == "pending" and oc("busy") == "pending", "a download on the last page of the queue counts as queued")
    c.q = ["x1", "x2", "x3", "busy"]
    store.sync_queue(c)
    check(oc("gone") == "removed", "and once it is gone from every page, the grab is removed")

    # a grab with no download id can never be matched to the queue: left alone
    db.run("INSERT INTO grabs(source,instance,media_id,release_title,indexer,grabbed_at,kind) VALUES('radarr','radarr',7,'NoId','A',?,'single')", (at(300),))
    store.sync_queue(c)
    check(db.row("SELECT outcome FROM grabs WHERE release_title='NoId'")["outcome"] == "pending", "a grab without a download id stays pending")

    # export: removed grabs have no hours_to_outcome
    from app import export
    files = export.build_all(36500)
    rows = [l for l in files["grabs.csv"].splitlines() if ",removed," in l]
    check(rows and all(",removed,," in l for l in rows), "the export has no hours to outcome for a removed grab")

print(f"{sum(ok)}/{len(ok)} checks passed"); sys.exit(0 if all(ok) else 1)
