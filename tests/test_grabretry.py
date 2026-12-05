"""A retry of the same release from another indexer is its own grab; the quality profile is recorded for new grabs."""
import os, sys, tempfile
from datetime import timedelta
ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
sys.path.insert(0, ROOT)
os.environ["DATA_DIR"] = tempfile.mkdtemp()
ok = []
def check(c, msg):
    ok.append(bool(c)); print(("PASS " if c else "FAIL ") + msg)
from urllib.parse import urlencode
from app import config as cfg, db, main, store
from fastapi.testclient import TestClient

cfg.OFFSETS = [("5m", 300), ("24h", 86400)]
at = lambda minutes: store.iso(store.now() - timedelta(minutes=minutes))

class Fake:
    app, name = "sonarr", "sonarr"
    def __init__(self, recs, profiles=None): self.recs, self.profiles = recs, profiles
    def history(self, page): return {"records": self.recs, "pageSize": 200, "totalRecords": len(self.recs)}
    def quality_profiles(self):
        if self.profiles is None: raise RuntimeError("no profiles")
        return self.profiles

def grabbed(dl, ix, minutes, profile=4, title="Show.S01E02.1080p.WEB-GRP"):
    return {"eventType": "grabbed", "downloadId": dl, "sourceTitle": title, "date": at(minutes), "episodeId": 12,
            "data": {"indexer": ix}, "quality": {"quality": {"name": "WEBDL-1080p"}}, "customFormatScore": 100,
            "series": {"title": "Show", "qualityProfileId": profile}, "episode": {"seasonNumber": 1, "episodeNumber": 2}}
def outcome(et, dl, minutes): return {"eventType": et, "downloadId": dl, "date": at(minutes), "episodeId": 12}

with TestClient(main.app, follow_redirects=False) as cl:
    worker_stop = __import__("app.worker", fromlist=["stop"]).stop; worker_stop.set()
    cl.post("/setup", content=urlencode({"password": "longenough1", "again": "longenough1"}), headers={"content-type": "application/x-www-form-urlencoded"})
    check(db.row("SELECT v FROM kv WHERE k='quality_profile_since'") is not None, "the start of quality profile recording is noted")

    # ---- the case from the report: NZBgeek's download fails, Sonarr grabs the same release from NinjaCentral, which imports
    recs = [grabbed("dl-geek", "NZBgeek", 20), outcome("downloadFailed", "dl-geek", 15),
            grabbed("dl-ninja", "NinjaCentral", 14), outcome("downloadFolderImported", "dl-ninja", 5)]
    store.sync_history(Fake(recs, [{"id": 4, "name": "WEB-1080p"}]))
    g = {r["indexer"]: r for r in db.rows("SELECT * FROM grabs")}
    check(set(g) == {"NZBgeek", "NinjaCentral"}, f"both grabs are recorded: {sorted(g)}")
    check(g["NZBgeek"]["outcome"] == "failed" and g["NinjaCentral"]["outcome"] == "imported", "each has its own outcome")
    check(g["NinjaCentral"]["download_id"] == "dl-ninja", "the retry keeps its own download id")
    check(db.row("SELECT count(*) n FROM probes WHERE grab_id=?", (g["NinjaCentral"]["id"],))["n"] >= 1, "the retry gets its own checks")
    check(g["NinjaCentral"]["quality_profile"] == "WEB-1080p", "the quality profile name is recorded")
    store.sync_history(Fake(recs, [{"id": 4, "name": "WEB-1080p"}]))
    check(db.row("SELECT count(*) n FROM grabs")["n"] == 2, "a second sync adds nothing")

    # ---- a record without a download id still lands on the same grab, and fills the id in
    db.run("DELETE FROM probes"); db.run("DELETE FROM grabs")
    gid, _, created = store.upsert_grab({"source": "sonarr", "instance": "sonarr", "media_id": 12, "release_title": "Rel.X", "indexer": "A",
                                         "grabbed_at": at(10), "download_id": None})
    gid2, _, created2 = store.upsert_grab({"source": "sonarr", "instance": "sonarr", "media_id": 12, "release_title": "Rel.X", "indexer": "A",
                                           "grabbed_at": at(9), "download_id": "dl-x"})
    check(created and not created2 and gid == gid2, "same name within 15 minutes, one without an id: the same grab")
    check(db.row("SELECT download_id FROM grabs WHERE id=?", (gid,))["download_id"] == "dl-x", "the missing download id is filled in")
    gid3, _, created3 = store.upsert_grab({"source": "sonarr", "instance": "sonarr", "media_id": 12, "release_title": "Rel.X", "indexer": "B",
                                           "grabbed_at": at(8), "download_id": None})
    check(not created3 and gid3 == gid, "a later record without an id still finds it")

    # ---- profiles: unreadable list = no profile, never an error; grabs from before the upgrade stay blank
    db.run("DELETE FROM probes"); db.run("DELETE FROM grabs")
    store.sync_history(Fake([grabbed("dl-p", "A", 30)], None))
    check(db.row("SELECT quality_profile FROM grabs")["quality_profile"] is None, "profiles not readable: grab recorded without one")
    db.run("UPDATE kv SET v=? WHERE k='quality_profile_since'", (at(20),))
    store.sync_history(Fake([grabbed("dl-p", "A", 30)], [{"id": 4, "name": "WEB-1080p"}]))
    check(db.row("SELECT quality_profile FROM grabs")["quality_profile"] is None, "a grab from before the upgrade is not given today's profile")
    db.run("UPDATE kv SET v=? WHERE k='quality_profile_since'", (at(40),))
    store.sync_history(Fake([grabbed("dl-p", "A", 30)], [{"id": 4, "name": "WEB-1080p"}]))
    gp = db.row("SELECT * FROM grabs")
    check(gp["quality_profile"] == "WEB-1080p", "a grab first seen without a profile (webhook) gets it at the next sync")
    page = cl.get(f"/grabs/{gp['id']}").text
    check("Profile <strong>WEB-1080p</strong>" in page, "the grab page shows the profile")
    db.run("UPDATE grabs SET quality_profile=NULL")
    check("Profile <strong>" not in cl.get(f"/grabs/{gp['id']}").text, "no profile: nothing shown")

print(f"{sum(ok)}/{len(ok)} checks passed"); sys.exit(0 if all(ok) else 1)
