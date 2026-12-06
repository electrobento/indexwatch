"""0.8.2: custom format names from Radarr/Sonarr are recorded for the grab and each search result, and shown on the
grab details page only (not the Grabs list, not exports)."""
import json, os, sqlite3, sys, tempfile
from datetime import timedelta
ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
sys.path.insert(0, ROOT)
os.environ["DATA_DIR"] = tempfile.mkdtemp()
ok = []
def check(c, msg):
    ok.append(bool(c)); print(("PASS " if c else "FAIL ") + msg)
from urllib.parse import urlencode
from app import config as cfg, db, export, main, store
from fastapi.testclient import TestClient

cfg.OFFSETS = [("5m", 300), ("24h", 86400)]
at = lambda minutes: store.iso(store.now() - timedelta(minutes=minutes))

check(store.cf_names(None) is None and store.cf_names("x") is None, "no format list at all: nothing recorded")
check(store.cf_names([]) == "[]", "an empty list is recorded as 'none matched'")
check(json.loads(store.cf_names([{"id": 1, "name": "Encouraged words"}, {"id": 2, "name": "x265"}])) == ["Encouraged words", "x265"],
      "objects with a name (history, search results) give their names")
check(json.loads(store.cf_names(["DV", "", None, "HDR10+"])) == ["DV", "HDR10+"], "plain names (webhooks) work, blanks are dropped")

# ---- an older database gets the new columns, and its rows stay empty
p = os.path.join(tempfile.mkdtemp(), "old.db"); c = sqlite3.connect(p)
c.executescript(db.SCHEMA.replace(",\n  cf_names TEXT", ""))
c.execute("INSERT INTO grabs(media_id,grabbed_at) VALUES(1,'2026-01-01T00:00:00Z')"); c.commit()
check("cf_names" not in {r[1] for r in c.execute("PRAGMA table_info(grabs)")}, "(the old layout has no format column)")
db._migrate(c)
check({"cf_names"} <= {r[1] for r in c.execute("PRAGMA table_info(grabs)")} and {"cf_names"} <= {r[1] for r in c.execute("PRAGMA table_info(candidates)")},
      "the upgrade adds the format columns to grabs and search results")
check(c.execute("SELECT cf_names FROM grabs").fetchone()[0] is None, "grabs from before the upgrade have no formats (nothing guessed)")
check(c.execute("SELECT v FROM settings WHERE k='schema_version'").fetchone()[0] == "9", "the database is now version 9")
c.close()

class Fake:
    app, name = "radarr", "radarr"
    def __init__(self, recs=(), rel=()): self.recs, self.rel = list(recs), list(rel)
    def history(self, page): return {"records": self.recs, "pageSize": 200, "totalRecords": len(self.recs)}
    def quality_profiles(self): return []
    def releases(self, media_id): return self.rel

def grabbed(dl, formats):
    r = {"eventType": "grabbed", "downloadId": dl, "sourceTitle": "Film.2024.2160p.WEB-DL-GRP", "date": at(20), "movieId": 7,
         "data": {"indexer": "Alpha"}, "quality": {"quality": {"name": "WEBDL-2160p"}}, "customFormatScore": 150,
         "movie": {"title": "Film", "year": 2024}}
    if formats is not None:
        r["customFormats"] = formats
    return r

with TestClient(main.app, follow_redirects=False) as cl:
    __import__("app.worker", fromlist=["stop"]).stop.set()
    cl.post("/setup", content=urlencode({"password": "longenough1", "again": "longenough1"}), headers={"content-type": "application/x-www-form-urlencoded"})
    store.sync_history(Fake([grabbed("dl-1", [{"id": 3, "name": "Encouraged words"}, {"id": 4, "name": "<b>HDR</b>"}]), grabbed("dl-2", None)]))
    g1 = db.row("SELECT * FROM grabs WHERE download_id='dl-1'"); g2 = db.row("SELECT * FROM grabs WHERE download_id='dl-2'")
    check(json.loads(g1["cf_names"]) == ["Encouraged words", "<b>HDR</b>"], "history sync records the grab's format names")
    check(g2["cf_names"] is None, "a history record without formats records none")

    # a webhook grab, then history sync fills its formats in
    w = main._grab_from_webhook("radarr", "radarr", {"downloadId": "dl-3", "movie": {"id": 8, "title": "Other", "year": 2023},
                                                      "release": {"releaseTitle": "Other.2023.1080p-GRP", "indexer": "Beta", "customFormats": ["Encouraged words"]}})
    check(json.loads(w["cf_names"]) == ["Encouraged words"], "a Radarr webhook's format names are read")
    w2 = main._grab_from_webhook("sonarr", "sonarr", {"downloadId": "dl-4", "series": {"title": "Show"}, "episodes": [{"id": 5, "seasonNumber": 1, "episodeNumber": 2}],
                                                       "release": {"releaseTitle": "Show.S01E02-GRP", "indexer": "Beta"},
                                                       "customFormatInfo": {"customFormats": [{"id": 1, "name": "Good group"}], "customFormatScore": 10}})
    check(json.loads(w2["cf_names"]) == ["Good group"], "a Sonarr webhook's format names (customFormatInfo) are read")
    gid, _, _ = store.upsert_grab({"source": "radarr", "instance": "radarr", "media_id": 9, "release_title": "R9",
                                   "indexer": "Alpha", "grabbed_at": at(10), "download_id": "dl-9"})
    store.upsert_grab({"source": "radarr", "instance": "radarr", "media_id": 9, "release_title": "R9", "indexer": "Alpha",
                       "grabbed_at": at(10), "download_id": "dl-9", "cf_names": store.cf_names([{"name": "Late"}])})
    check(json.loads(db.row("SELECT cf_names FROM grabs WHERE id=?", (gid,))["cf_names"]) == ["Late"], "a grab seen without formats gets them from a later record")
    store.upsert_grab({"source": "radarr", "instance": "radarr", "media_id": 9, "release_title": "R9", "indexer": "Alpha",
                       "grabbed_at": at(10), "download_id": "dl-9", "cf_names": store.cf_names([{"name": "Changed"}])})
    check(json.loads(db.row("SELECT cf_names FROM grabs WHERE id=?", (gid,))["cf_names"]) == ["Late"], "...and once recorded they are not overwritten")

    # search results
    pid = db.row("SELECT id FROM probes WHERE grab_id=? ORDER BY due_at LIMIT 1", (g1["id"],))["id"]
    rel = [{"guid": "a", "indexer": "Alpha", "title": "Film.2024.2160p.WEB-DL-GRP", "qualityWeight": 20, "customFormatScore": 150,
            "quality": {"quality": {"name": "WEBDL-2160p"}}, "customFormats": [{"id": 3, "name": "Encouraged words"}], "rejections": []},
           {"guid": "b", "indexer": "Gamma", "title": "Film.2024.1080p.WEB-DL-OTHER", "qualityWeight": 15, "customFormatScore": 0,
            "quality": {"quality": {"name": "WEBDL-1080p"}}, "customFormats": [], "rejections": []}]
    store.run_probe(Fake(rel=rel), {**db.row("SELECT * FROM probes WHERE id=?", (pid,)), "media_id": 7})
    cs = {r["indexer"]: r["cf_names"] for r in db.rows("SELECT * FROM candidates WHERE probe_id=?", (pid,))}
    check(json.loads(cs["Alpha"]) == ["Encouraged words"] and cs["Gamma"] == "[]", "each search result's format names are recorded")

    t = cl.get(f"/grabs/{g1['id']}").text
    check('Formats <span class="tag cf">Encouraged words</span>' in t, "the grab details page shows the grab's formats")
    check(t.count('<span class="tag cf">Encouraged words</span>') == 2, "...and the formats of each search result that has some")
    check("&lt;b&gt;HDR&lt;/b&gt;" in t and "<b>HDR</b>" not in t, "format names are escaped")
    t2 = cl.get(f"/grabs/{g2['id']}").text
    check('class="tag cf"' not in t2 and "Formats" not in t2, "a grab with no formats shows no Formats label")
    check("Encouraged words" not in cl.get("/grabs").text, "the Grabs list does not show formats")
    files = export.build_all(days=90, source="all", instance="all", with_names=True)
    check(not any("Encouraged words" in v for v in files.values()), "exports do not include format names")

print(f"{sum(ok)}/{len(ok)} checks passed")
sys.exit(0 if all(ok) else 1)
