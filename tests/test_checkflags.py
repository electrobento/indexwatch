"""Incomplete checks and daily check limits: the indexer list stored with each check, the flag when a missing indexer comes
back within 3 days, Radarr/Sonarr's own failure reports, the Grabs filter and bulk exclude, and the per-indexer limit."""
import os, sys, tempfile
from datetime import timedelta
ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
sys.path.insert(0, ROOT)
os.environ["DATA_DIR"] = tempfile.mkdtemp()
ok = []
def check(c, msg):
    ok.append(bool(c)); print(("PASS " if c else "FAIL ") + msg)
from urllib.parse import urlencode
from app import config as cfg, db, indexers, lineup, main, prefs, store
from fastapi.testclient import TestClient

FORM = {"content-type": "application/x-www-form-urlencoded"}
def post(cl, path, **kw): return cl.post(path, content=urlencode(kw), headers=FORM)
cfg.OFFSETS = [("5m", 300), ("24h", 86400)]
ago = lambda days: store.iso(store.now() - timedelta(days=days))
def entry(i, name, on=True): return {"id": i, "name": name, "enableRss": on, "enableAutomaticSearch": on, "enableInteractiveSearch": on}

class Fake:
    """A Sonarr with a changeable indexer list and health report. Every search returns one release per active indexer."""
    app, name = "sonarr", "sonarr"
    def __init__(self): self.list, self.health_msgs, self.searches, self.quiet = [], [], 0, set()
    def indexers(self): return self.list
    def health(self): return self.health_msgs
    def releases(self, media_id):
        self.searches += 1
        return [{"guid": f"{it['name']}{media_id}", "indexer": it["name"], "title": f"Rel.{media_id}", "quality": {"quality": {"name": "WEBDL-1080p"}},
                 "qualityWeight": 20, "customFormatScore": 100, "size": 1, "ageHours": 1.0, "rejections": []}
                for it in self.list if it.get("enableInteractiveSearch") and it["name"] not in self.quiet]

n = [0]
def new_check():
    """A grab with one final check that is due now. Returns (grab id, probe row for run_probe)."""
    n[0] += 1
    gid = db.run("INSERT INTO grabs(source,instance,media_id,media_title,download_id,release_title,indexer,cf_score,grabbed_at,outcome,kind) "
                 "VALUES('sonarr','sonarr',?,?,?,?,'A',100,?,'imported','single')", (n[0], f"Show {n[0]}", f"d{n[0]}", f"Rel.{n[0]}", ago(1))).lastrowid
    pid = db.run("INSERT INTO probes(grab_id,label,due_at) VALUES(?, '24h', ?)", (gid, store.iso(store.now()))).lastrowid
    return gid, {"id": pid, "label": "24h", "attempts": 0, "media_id": n[0]}
def flag(p): return (lineup.check_flags([p["id"]]).get(p["id"]) or {}).get("flag")
def status(p): return db.row("SELECT status, error FROM probes WHERE id=?", (p["id"],))

with TestClient(main.app, follow_redirects=False) as cl:
    post(cl, "/setup", password="longenough1", again="longenough1")
    db.run("INSERT OR REPLACE INTO instances(slot,app,name,url,api_key,enabled) VALUES('sonarr','sonarr','TV','http://x','k',1)")
    c = Fake()

    # ---- reading Radarr/Sonarr's failure report
    check(lineup.failing_names([{"source": "IndexerStatusCheck", "type": "warning", "message": "Indexers unavailable due to failures: A, Bee"},
                                {"source": "IndexerLongTermStatusCheck", "message": "Indexers unavailable due to failures for more than 6 hours: C"},
                                {"source": "DownloadClientCheck", "message": "Unable to communicate with: X"}, "junk"]) == {"A", "Bee", "C"},
          "health messages: failing indexer names are read, other messages ignored")

    # ---- a normal check stores the list and is not flagged
    c.list = [entry(1, "A"), entry(2, "B")]
    g1, p1 = new_check(); store.run_probe(c, p1)
    rows = {r["name"]: r["state"] for r in db.rows("SELECT name,state FROM probe_lineup WHERE probe_id=?", (p1["id"],))}
    check(status(p1)["status"] == "done" and rows == {"A": "active", "B": "active"}, "a check stores the indexer list it ran with")
    check(flag(p1) is None, "every indexer there: not flagged")

    # ---- Hydra removes B during an outage, then puts it back
    c.list = [entry(1, "A")]
    g2, p2 = new_check(); store.run_probe(c, p2)
    check(flag(p2) == "waiting", "B missing at the check: waiting to settle, not flagged yet")
    check(f"/grabs/{g2}" in cl.get("/grabs?checks=waiting").text and f"/grabs/{g2}\"" not in cl.get("/grabs?checks=incomplete").text,
          "Grabs filter: listed under Waiting, not under Incomplete")
    page = cl.get(f"/grabs/{g2}").text
    check("waiting to settle" in page and "this check will be flagged incomplete" in page, "the grab page explains the wait")
    c.list = [entry(5, "B"), entry(1, "A")]          # back, under a new id (Hydra re-adds it)
    indexers.sync_names("sonarr", c.list)
    check(flag(p2) == "incomplete" and flag(p1) is None, "B came back within 3 days: that check is now incomplete, the earlier one is not")
    page = cl.get(f"/grabs/{g2}").text
    check("Incomplete check." in page and "B was missing" in page and "It still counts unless you exclude it" in page, "the grab page says which indexer and that it still counts")
    check(f"/grabs/{g2}\"" in cl.get("/grabs?checks=incomplete").text, "Grabs filter: listed under Incomplete")
    check("24h: incomplete" in cl.get("/grabs").text, "the Grabs list marks the check")
    check(db.row("SELECT excluded FROM grabs WHERE id=?", (g2,))["excluded"] == 0, "nothing is excluded automatically")

    # ---- Prowlarr switches C's search off, then back on
    c.list = [entry(1, "A"), entry(5, "B"), entry(3, "C")]
    indexers.sync_names("sonarr", c.list)
    c.list = [entry(1, "A"), entry(5, "B"), entry(3, "C", on=False)]
    g3, p3 = new_check(); store.run_probe(c, p3)
    check(db.row("SELECT state FROM probe_lineup WHERE probe_id=? AND name='C'", (p3["id"],))["state"] == "disabled" and flag(p3) == "waiting",
          "search switched off at the check: recorded as disabled, waiting")
    c.list = [entry(1, "A"), entry(5, "B"), entry(3, "C")]
    indexers.sync_names("sonarr", c.list)
    check(flag(p3) == "incomplete", "switched back on: incomplete")

    # ---- a deliberate removal never flags anything
    c.list = [entry(1, "A"), entry(5, "B")]
    g4, p4 = new_check(); store.run_probe(c, p4)
    check(flag(p4) == "waiting", "C removed: waiting at first")
    db.run("UPDATE probes SET ran_at=? WHERE id=?", (ago(3.5), p4["id"]))
    check(flag(p4) is None and g4 not in lineup.grab_ids("waiting"), "after 3 days without C coming back, the check settles as complete")
    indexers.sync_names("sonarr", [entry(1, "A"), entry(5, "B"), entry(3, "C")])
    check(flag(p4) is None, "coming back more than 3 days after the check does not flag it")

    # ---- an indexer added after a check is not 'missing' from it
    c.list = [entry(1, "A"), entry(5, "B"), entry(3, "C")]
    g5, p5 = new_check(); store.run_probe(c, p5)
    indexers.sync_names("sonarr", c.list + [entry(9, "Newcomer")])
    check(flag(p5) is None and "Newcomer" not in {r["name"] for r in db.rows("SELECT name FROM probe_lineup WHERE probe_id=?", (p5["id"],))},
          "a new indexer added later does not flag earlier checks")

    # ---- Radarr/Sonarr report an indexer as failing: flagged at once
    c.health_msgs = [{"source": "IndexerStatusCheck", "type": "warning", "message": "Indexers unavailable due to failures: B"}]
    g6b, p6b = new_check(); store.run_probe(c, p6b)
    check(flag(p6b) != "incomplete" and db.row("SELECT state FROM probe_lineup WHERE probe_id=? AND name='B'", (p6b["id"],))["state"] == "active",
          "issue #18: an indexer the health message names but that returned results is not flagged")
    c.quiet = {"B"}
    g6, p6 = new_check(); store.run_probe(c, p6)
    c.quiet = set()
    check(flag(p6) == "incomplete" and lineup.check_flags([p6["id"]])[p6["id"]]["failing"] == ["B"], "an indexer in Radarr/Sonarr's backoff flags the check straight away")
    check("reported B as unavailable because of failures" in cl.get(f"/grabs/{g6}").text, "the grab page names it")
    c.health_msgs = []
    c.list = [entry(1, "A"), entry(5, "B"), entry(3, "C"), entry(9, "Newcomer")]

    # ---- the list cannot be read: the check still runs, with no list and no flag
    class NoList(Fake):
        def indexers(self): raise RuntimeError("down")
    nl = NoList(); nl.list = c.list
    g7, p7 = new_check(); store.run_probe(nl, p7)
    check(status(p7)["status"] == "done" and not db.row("SELECT 1 FROM probe_lineup WHERE probe_id=?", (p7["id"],)) and flag(p7) is None,
          "indexer list not readable: the check runs as before, unflagged")

    # ---- bulk exclude
    flagged = set(lineup.grab_ids("incomplete"))
    check(flagged == {g2, g3, g6}, f"exactly the flagged grabs: {sorted(flagged)}")
    page = cl.get("/grabs?checks=incomplete").text
    check("Exclude flagged checks (3 grabs)" in page, "the button says how many grabs it would exclude")
    r = cl.post("/grabs/exclude-flagged")
    check(r.status_code == 303 and r.headers["location"].startswith("/grabs?checks=incomplete"), "bulk exclude returns to the filtered list")
    check({r["id"] for r in db.rows("SELECT id FROM grabs WHERE excluded=1")} == flagged, "every flagged grab, and only those, is excluded")
    page = cl.get(r.headers["location"]).text
    check("are now excluded" in page and "Exclude flagged checks (" not in page, "done message, and no button once nothing is left to exclude")
    db.run("UPDATE grabs SET excluded=0")

    # ---- merging carries the stored lists
    db.run("INSERT INTO grabs(source,instance,media_id,media_title,indexer,grabbed_at) VALUES('sonarr','sonarr',99,'x','OldName',?)", (ago(1),))
    db.run("INSERT INTO probe_lineup(probe_id,instance,name,state) VALUES(?, 'sonarr', 'OldName', 'removed')", (p1["id"],))
    indexers.merge("OldName", "A")
    names = [r["name"] for r in db.rows("SELECT name FROM probe_lineup WHERE probe_id=?", (p1["id"],))]
    check("OldName" not in names and names.count("A") == 1, "merging two names rewrites the stored lists without duplicates")

    # ---- daily check limits
    cl.get("/settings")
    r = post(cl, "/settings/limits", name_0="A", limit_0="zero", name_1="B", limit_1="")
    check(r.status_code == 400 and "whole number" in r.text and 'data-start="experimental"' in r.text and prefs.get("A") is None, "a bad limit is refused on its own tab, nothing saved")
    used = lineup.used_today("A")
    r = post(cl, "/settings/limits", name_0="A", limit_0=str(used + 1), name_1="B", limit_1="")
    check(r.status_code == 303 and prefs.get("A")["daily_limit"] == used + 1 and prefs.get("B") is None, "limits save; an empty box stores nothing")
    check(f">{used}</td>" in cl.get("/settings").text, "the Settings page shows checks used in the last 24 hours")
    g8, p8 = new_check(); store.run_probe(c, p8)
    check(status(p8)["status"] == "done", "under the limit: the check runs")
    before = c.searches
    g9, p9 = new_check(); store.run_probe(c, p9)
    st = status(p9)
    check(st["status"] == "skipped" and st["error"].startswith(lineup.LIMIT_ERROR) and "A" in st["error"] and c.searches == before,
          f"over the limit: skipped without searching ({st['error']})")
    store.reconcile_probes()
    check(status(p9)["status"] == "skipped", "a skipped-for-limit check is not put back by the failed-download rule")
    check("daily check limit reached" in cl.get(f"/grabs/{g9}").text, "the grab page says why it was skipped")
    c.list = [entry(5, "B"), entry(3, "C")]                      # A is no longer searched by this instance
    g10, p10 = new_check(); store.run_probe(c, p10)
    check(status(p10)["status"] == "done", "an indexer the check would not search does not hold it back")
    db.run("UPDATE probes SET ran_at=? WHERE status='done'", (ago(1.1),))
    c.list = [entry(1, "A"), entry(5, "B")]
    g11, p11 = new_check(); store.run_probe(c, p11)
    check(status(p11)["status"] == "done", "checks older than 24 hours no longer count against the limit")
    post(cl, "/settings/limits", name_0="A", limit_0="")
    check(prefs.get("A") is None, "clearing the box removes the limit")

print(f"{sum(ok)}/{len(ok)} checks passed")
sys.exit(0 if all(ok) else 1)
