"""Issue #15: run the final check again, hold checks after sleep, skip very late early checks, health read after the search."""
import os, sys, tempfile
from datetime import timedelta
ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
sys.path.insert(0, ROOT)
os.environ["DATA_DIR"] = tempfile.mkdtemp()
ok = []
def check(c, msg):
    ok.append(bool(c)); print(("PASS " if c else "FAIL ") + msg)
from urllib.parse import urlencode
from app import config as cfg, db, lineup, main, store, worker
from fastapi.testclient import TestClient

cfg.OFFSETS = [("5m", 300), ("24h", 86400)]
ago = lambda **kw: store.iso(store.now() - timedelta(**kw))

class Fake:
    app, name = "sonarr", "sonarr"
    def __init__(self): self.names, self.after, self.broken, self.searched, self.quiet = ["A", "B"], [], False, 0, set()
    def indexers(self): return [{"id": i, "name": n, "enableInteractiveSearch": True} for i, n in enumerate(self.names)]
    def health(self): return self.after if self.searched else []
    def releases(self, media_id):
        if self.broken: raise RuntimeError("network down")
        self.searched += 1
        return [{"guid": n, "indexer": n, "title": "Rel", "qualityWeight": 1, "customFormatScore": 1, "rejections": []} for n in self.names if n not in self.quiet]
    def close(self): pass

def probe(pid): return db.row("SELECT * FROM probes WHERE id=?", (pid,))
def found(pid): return sorted(r["indexer"] for r in db.rows("SELECT indexer FROM candidates WHERE probe_id=?", (pid,)))

# ---- waking from sleep
check(worker.tick(1000) is False and worker.tick(1010) is False, "normal ticking holds nothing")
check(worker.tick(1500) is True and worker.tick(1520) is True, "a jump in the clock holds the checks")
check(worker.tick(1528) is True and worker.tick(2000) is True, "waking again for a moment starts the wait over")
t = 2000
while t < 2000 + worker.RESUME_WAIT - 10:
    t += 10; worker.tick(t)
check(worker.tick(2000 + worker.RESUME_WAIT + 1) is False, "after staying awake for the whole wait, checks run")

with TestClient(main.app, follow_redirects=False) as cl:
    worker.stop.set()          # the test drives the checks itself
    if worker.THREAD: worker.THREAD.join(15)
    cl.post("/setup", content=urlencode({"password": "longenough1", "again": "longenough1"}), headers={"content-type": "application/x-www-form-urlencoded"})
    c = Fake(); main.CLIENTS["sonarr"] = c
    gid = db.run("INSERT INTO grabs(source,instance,media_id,media_title,indexer,grabbed_at,outcome) VALUES('sonarr','sonarr',1,'Show','A',?,'imported')", (ago(days=2),)).lastrowid
    add = lambda label, due: db.run("INSERT INTO probes(grab_id,label,due_at) VALUES(?,?,?)", (gid, label, due)).lastrowid
    early, final = add("5m", ago(minutes=40)), add("24h", ago(hours=5))

    # ---- late early check
    check(store.skip_late_early() == 1 and probe(early)["status"] == "skipped" and probe(final)["status"] == "scheduled",
          "a very late early check is skipped; a late final check still runs")
    store.reconcile_probes()
    check(probe(early)["status"] == "skipped", "and stays skipped")
    check("could not run on time" in cl.get(f"/grabs/{gid}").text, "the grab page says why")
    db.run("UPDATE probes SET status='scheduled', due_at=? WHERE id=?", (ago(minutes=5), early))
    check(store.skip_late_early() == 0, "an early check a few minutes late still runs")
    db.run("UPDATE probes SET status='skipped', error='too late' WHERE id=?", (early,))

    # ---- failures the search itself ran into
    c.names = ["A"]; c.after = [{"source": "IndexerStatusCheck", "message": "All indexers are unavailable due to failures"}]
    store.run_probe(c, {"id": final, "label": "24h", "attempts": 0, "media_id": 1})
    check((lineup.check_flags([final])[final])["flag"] is None, "issue #18: an indexer that returned results is not flagged, whatever the health message says")
    c.searched = 0; c.names, c.quiet = ["A", "B"], {"B"}
    store.run_probe(c, {"id": final, "label": "24h", "attempts": 0, "media_id": 1})
    fl = lineup.check_flags([final])[final]
    check(fl["flag"] == "incomplete" and fl["failing"] == ["B"], "a failure reported only after the search flags the silent indexer, also when no names are given")
    c.quiet = set()

    # ---- run again
    page = cl.get(f"/grabs/{gid}").text
    check(page.count('aria-label="Run the 24h check again"') == 1 and "check again" not in page.replace('aria-label="Run the 24h check again"', ''), "one button: on the final check only (the early check is long past its window)")
    c.names, c.after = ["A", "B"], []
    c.broken = True
    r = cl.post(f"/grabs/{gid}/recheck")
    check(r.status_code == 303 and probe(final)["rerun_requested"] and "queued to run again" in cl.get(f"/grabs/{gid}").text, "the button queues it")
    store.run_rerun(c, store.next_rerun(["sonarr"]))
    p = probe(final)
    check(p["status"] == "done" and found(final) == ["A"] and not p["rerun_requested"] and "network down" in p["rerun_error"], "a failed rerun keeps the old results")
    check("did not work" in cl.get(f"/grabs/{gid}").text, "and says so")
    c.broken = False
    cl.post(f"/grabs/{gid}/recheck")
    store.run_rerun(c, store.next_rerun(["sonarr"]))
    p = probe(final)
    check(found(final) == ["A", "B"] and p["rerun_at"] and not p["rerun_error"] and store.next_rerun(["sonarr"]) is None, "a rerun replaces the results")
    check(lineup.check_flags([final])[final]["flag"] is None, "and the incomplete flag goes with the old results")
    check("Ran again on" in cl.get(f"/grabs/{gid}").text, "the page marks it")
    check(probe(early)["status"] == "skipped", "the early check is untouched")
    # ---- 0.8.2: the early check can be run again, but only within 15 minutes of its time
    FORM = {"content-type": "application/x-www-form-urlencoded"}
    db.run("UPDATE probes SET status='done', error=NULL, due_at=? WHERE id=?", (ago(minutes=10), early))
    page = cl.get(f"/grabs/{gid}").text
    check('aria-label="Run the 5m check again"' in page and "Possible until" in page and 'name="label" value="5m"' in page,
          "0.8.2: an early check 10 minutes after its time has its own Run again button, which says until when")
    cl.post(f"/grabs/{gid}/recheck", content="label=5m", headers=FORM)
    check(probe(early)["rerun_requested"] and not probe(final)["rerun_requested"], "0.8.2: it queues the early check, not the final one")
    store.run_rerun(c, store.next_rerun(["sonarr"]))
    check(probe(early)["rerun_at"] and found(early) == ["A", "B"], "0.8.2: the early check's results are replaced")
    db.run("UPDATE probes SET due_at=?, rerun_at=NULL WHERE id=?", (ago(minutes=16), early))
    page = cl.get(f"/grabs/{gid}").text
    check('aria-label="Run the 5m check again"' not in page and 'aria-label="Run the 24h check again"' in page,
          "0.8.2: 16 minutes after its time the early check's button is gone; the final check keeps its button")
    cl.post(f"/grabs/{gid}/recheck", content="label=5m", headers=FORM)
    check(not probe(early)["rerun_requested"], "0.8.2: a late request for the early check is ignored")
    cl.post(f"/grabs/{gid}/recheck", content="label=nonsense", headers=FORM)
    check(not probe(final)["rerun_requested"], "0.8.2: an unknown check label does nothing")
    db.run("UPDATE grabs SET outcome='failed' WHERE id=?", (gid,))
    cl.post(f"/grabs/{gid}/recheck")
    check(not probe(final)["rerun_requested"] and '/recheck"' not in cl.get(f"/grabs/{gid}").text, "no rerun for a failed download")

print(f"{sum(ok)}/{len(ok)} checks passed")
sys.exit(0 if all(ok) else 1)
