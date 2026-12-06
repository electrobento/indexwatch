"""Issue #24: mark an incomplete check as reviewed. It keeps counting; the flag stops asking for attention."""
import os, sys, tempfile
from datetime import timedelta
ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
sys.path.insert(0, ROOT)
os.environ["DATA_DIR"] = tempfile.mkdtemp()
ok = []
def check(c, msg):
    ok.append(bool(c)); print(("PASS " if c else "FAIL ") + msg)
from urllib.parse import urlencode
from app import analysis, config as cfg, db, lineup, main, store
from fastapi.testclient import TestClient

FORM = {"content-type": "application/x-www-form-urlencoded"}
def post(cl, path, **kw): return cl.post(path, content=urlencode(kw), headers=FORM)
cfg.OFFSETS = [("5m", 300), ("24h", 86400)]
ago = lambda **kw: store.iso(store.now() - timedelta(**kw))

def grab(n, returned=True, missing=False):
    """A grab with a done 5m and 24h check. The 24h check had B missing; B came back (incomplete) or not yet (waiting)."""
    gid = db.run("INSERT INTO grabs(source,instance,media_id,media_title,download_id,release_title,indexer,cf_score,grabbed_at,outcome,kind) "
                 "VALUES('sonarr','sonarr',?,?,?,?,'A',100,?,'imported','single')", (n, f"Show {n}", f"d{n}", f"Rel.{n}", ago(days=2))).lastrowid
    for label, ran in (("5m", ago(days=2)), ("24h", ago(days=1))):
        pid = db.run("INSERT INTO probes(grab_id,label,due_at,ran_at,status) VALUES(?,?,?,?,'done')", (gid, label, ran, ran)).lastrowid
        db.run("INSERT INTO candidates(probe_id,guid,indexer,title,quality,quality_weight,cf_score,size,age_hours,rejections,is_pack) "
               "VALUES(?,?,'A',?, 'WEBDL-1080p',20,100,1,1.0,'[]',0)", (pid, f"g{pid}", f"Rel.{n}"))
        db.run("INSERT INTO probe_lineup(probe_id,instance,name,state) VALUES(?,?,?,?)", (pid, "sonarr", "A", "active"))
        if label == "24h":
            db.run("INSERT INTO probe_lineup(probe_id,instance,name,state,returned_at) VALUES(?,?,?,?,?)",
                   (pid, "sonarr", "B", "removed", ago(hours=5) if returned else None))
    return gid
def probe(gid, label="24h"): return db.row("SELECT * FROM probes WHERE grab_id=? AND label=?", (gid, label))

with TestClient(main.app, follow_redirects=False) as cl:
    __import__("app.worker", fromlist=["stop"]).stop.set()
    post(cl, "/setup", password="longenough1", again="longenough1")
    g1, g2, gw = grab(1), grab(2), grab(3, returned=False)
    check(sorted(lineup.grab_ids("incomplete")) == [g1, g2] and lineup.grab_ids("reviewed") == [], "two grabs start flagged incomplete, none reviewed")
    page = cl.get(f"/grabs/{g1}").text
    check("Mark as reviewed" in page and 'name="reviewed" value="1"' in page, "the grab page offers Mark as reviewed on the incomplete check")
    check("Mark as reviewed" not in cl.get(f"/grabs/{gw}").text, "a check only waiting to settle has no button yet")
    before = analysis.build_report(90, "all", "all")
    r = post(cl, f"/grabs/{g1}/review", label="24h", reviewed="1")
    check(r.status_code == 303 and probe(g1)["flag_reviewed"], "Mark as reviewed records it")
    check(lineup.grab_ids("incomplete") == [g2] and lineup.grab_ids("reviewed") == [g1], "the grab moves from Flagged incomplete to Incomplete, reviewed")
    check(analysis.build_report(90, "all", "all") == before, "it still counts: the Indexers page numbers are unchanged")
    page = cl.get(f"/grabs/{g1}").text
    check("incomplete, reviewed" in page and "You marked this check as reviewed" in page and "Undo reviewed" in page, "the grab page shows it as reviewed, with Undo")
    lst = cl.get("/grabs").text
    check("24h: incomplete, reviewed" in lst and lst.count("24h: incomplete<") == 1, "the Grabs list shows a grey reviewed chip for it, the other stays flagged")
    check("Incomplete, reviewed" in cl.get("/grabs?checks=reviewed").text and f'href="/grabs/{g1}"' in cl.get("/grabs?checks=reviewed").text
          and f'href="/grabs/{g1}"' not in cl.get("/grabs?checks=incomplete").text, "the Checks filter lists it under Incomplete, reviewed only")
    post(cl, "/grabs/exclude-flagged")
    check(db.row("SELECT excluded FROM grabs WHERE id=?", (g2,))["excluded"] == 1 and db.row("SELECT excluded FROM grabs WHERE id=?", (g1,))["excluded"] == 0,
          "Exclude flagged checks leaves the reviewed grab alone")
    post(cl, f"/grabs/{g1}/review", label="24h", reviewed="0")
    check(not probe(g1)["flag_reviewed"] and g1 in lineup.grab_ids("incomplete"), "Undo reviewed flags it again")
    post(cl, f"/grabs/{g1}/review", label="5m", reviewed="1")
    check(not probe(g1, "5m")["flag_reviewed"], "a check that is not incomplete cannot be marked")
    post(cl, f"/grabs/{gw}/review", label="24h", reviewed="1")
    check(not probe(gw)["flag_reviewed"], "a check waiting to settle cannot be marked")
    check(post(cl, f"/grabs/{g1}/review", label="nope", reviewed="1").status_code == 404, "an unknown check is a 404")

    # running the check again clears the mark
    post(cl, f"/grabs/{g1}/review", label="24h", reviewed="1")
    class Fake:
        app, name = "sonarr", "sonarr"
        def releases(self, media_id): return []
    store.run_rerun(Fake(), {"id": probe(g1)["id"], "label": "24h", "media_id": 1})
    check(not probe(g1)["flag_reviewed"], "running the check again clears the reviewed mark (new results)")

print(f"{sum(ok)}/{len(ok)} checks passed")
sys.exit(0 if all(ok) else 1)
