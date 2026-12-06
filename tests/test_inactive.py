"""Removed and disabled indexers: forgotten as merge targets, hidden on the Indexers page after a grace period, never
judged when the information is not safe to use."""
import os, sys, tempfile
from datetime import timedelta
ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
sys.path.insert(0, ROOT)
D = tempfile.mkdtemp(); os.environ["DATA_DIR"] = D
ok = []
def check(c, msg):
    ok.append(bool(c)); print(("PASS " if c else "FAIL ") + msg)
from urllib.parse import urlencode
from app import analysis, db, indexers, main, store
from fastapi.testclient import TestClient

FORM = {"content-type": "application/x-www-form-urlencoded"}
def post(cl, path, **kw): return cl.post(path, content=urlencode(kw), headers=FORM)
now = store.iso(store.now())
ago = lambda days: store.iso(store.now() - timedelta(days=days))
def grab(title, indexer, cands=()):
    gid = db.run("INSERT INTO grabs(source,instance,media_id,media_title,download_id,release_title,indexer,cf_score,grabbed_at,outcome,kind) VALUES('sonarr','sonarr',?,?,?,?,?,?,?,'imported','single')",
                 (abs(hash(title)) % 10000, title, "d" + title, title + ".rel", indexer, 100, now)).lastrowid
    pid = db.run("INSERT INTO probes(grab_id,label,due_at,ran_at,status) VALUES(?, '24h',?,?, 'done')", (gid, now, now)).lastrowid
    for ix in cands:
        db.run("INSERT INTO candidates(probe_id,guid,indexer,title,quality,quality_weight,cf_score,size,age_hours,rejections,is_pack) VALUES(?,?,?,?,?,?,?,?,?,?,0)",
               (pid, ix + title, ix, title, "WEBDL-1080p", 20, 100, 1, 1.0, "[]"))
    return gid
def entry(i, name, **flags): return {"id": i, "name": name, "enableRss": True, "enableAutomaticSearch": True, "enableInteractiveSearch": True, **flags}
def state(name): return (indexers.activity().get(name) or {}).get("state")
def hidden(name): return (indexers.activity().get(name) or {}).get("hidden")
def set_status_age(slot, name, days): db.run("UPDATE indexer_status SET last_active=? WHERE instance=? AND name=?", (ago(days), slot, name))
def set_first(slot, days): db.run("UPDATE kv SET v=? WHERE k=?", (ago(days), f"indexer_first:{slot}"))

with TestClient(main.app, follow_redirects=False) as cl:
    post(cl, "/setup", password="longenough1", again="longenough1")
    db.run("INSERT OR REPLACE INTO instances(slot,app,name,url,api_key,enabled) VALUES('sonarr','sonarr','TV','http://x','k',1)")
    main.CLIENTS["sonarr"] = object()
    g1 = grab("Alpha", "Alive", ["Alive", "Gone"]); g2 = grab("Bravo", "Gone", ["Gone"]); g3 = grab("Charlie", "Off", ["Off", "Alive"]); g4 = grab("Delta", "Old", ["Old"])

    # ---- nothing is judged before the indexer list has been read
    check(indexers.activity() == {}, "no judgement before an enabled instance's list has ever been read")
    page = cl.get("/").text
    check("removed or disabled" not in page and ">Removed<" not in page, "the Indexers page is unchanged until then")

    # ---- the first reading
    indexers.sync_names("sonarr", [entry(1, "Alive"), entry(2, "Gone"), entry(3, "Off"), entry(4, "Pruned Away")])
    check(state("Alive") == "active" and state("Gone") == "active" and state("Old") == "removed", "first reading: listed names active, a name with history that is not listed is removed")
    check(hidden("Old") is False, "a name never seen in a list waits out the grace period from the first reading")
    check("Pruned Away" in indexers.targets("Alive"), "a listed indexer without history is a merge target")

    # ---- cleanup: gone from the list means gone from the merge targets
    indexers.sync_names("sonarr", [entry(1, "Alive"), entry(3, "Off")])
    check("Pruned Away" not in indexers.targets("Alive") and "Pruned Away" not in indexers.known_names(), "a deleted indexer without history disappears from the merge page")
    check(db.row("SELECT count(*) n FROM indexer_seen WHERE instance='sonarr'")["n"] == 2, "its remembered id is gone")
    check("Gone" in indexers.targets("Alive") and "Gone" in indexers.known_names(), "a deleted indexer WITH history is still there (its history is real)")
    check(state("Gone") == "removed" and hidden("Gone") is False, "removed, but not hidden yet (grace period)")
    check(db.row("SELECT count(*) n FROM grabs WHERE indexer='Gone'")["n"] == 1 and db.row("SELECT count(*) n FROM candidates WHERE indexer='Gone'")["n"] >= 2, "nothing in the history was touched")

    # ---- disabled = interactive search off
    indexers.sync_names("sonarr", [entry(1, "Alive"), entry(3, "Off", enableRss=False, enableAutomaticSearch=False, enableInteractiveSearch=False)])
    check(state("Off") == "disabled" and state("Alive") == "active", "interactive search off: disabled")
    indexers.sync_names("sonarr", [entry(1, "Alive"), {"id": 3, "name": "Off", "enableInteractiveSearch": False}])
    check(state("Off") == "disabled", "only the interactive switch matters")
    indexers.sync_names("sonarr", [entry(1, "Alive"), {"id": 3, "name": "Off"}])
    check(state("Off") == "active", "a list without the flag counts as active")
    indexers.sync_names("sonarr", [entry(1, "Alive"), entry(3, "Off", enableInteractiveSearch=False), entry(5, "Off")])
    check(state("Off") == "active", "two entries with one name: active when either has search on")
    indexers.sync_names("sonarr", [entry(1, "Alive"), entry(3, "Off", enableInteractiveSearch=False)])
    check(state("Off") == "disabled", "...and disabled when none has")

    # ---- the grace period
    check(hidden("Off") is False and hidden("Gone") is False, "within the grace period nothing is hidden")
    set_status_age("sonarr", "Off", 4); set_status_age("sonarr", "Gone", 4); set_first("sonarr", 10)
    check(hidden("Off") is True and hidden("Gone") is True and hidden("Alive") is False, "after 3 days a disabled or removed indexer is hidden; an active one never is")
    check(hidden("Old") is True, "a never-listed name is hidden once the lists have been read for 3 days")
    set_status_age("sonarr", "Off", 2)
    check(hidden("Off") is False, "inside the grace period it stays visible (a short outage hides nothing)")
    set_status_age("sonarr", "Off", 4)

    # ---- the page
    page = cl.get("/").text
    check("3 indexers that are removed or disabled in Radarr/Sonarr are hidden from this table." in page and "Their grab counts are still included in the column headings." in page and 'href="/?days=90&amp;source=all&amp;instance=all&amp;show=inactive">Show them</a>' in page,
          "the Indexers page hides them and says so, with a link to show them")
    check('class="name sep">Gone' not in page and 'class="name sep">Off' not in page and 'class="name sep">Old' not in page and 'class="name sep">Alive' in page, "hidden rows are not in the table")
    check(analysis.build_report(90, "all", "all")["n_grabs"] == 4 and "<b>4</b> grabs" in page, "totals still count all their grabs")
    page2 = cl.get("/?show=inactive&days=30&source=sonarr").text
    check('class="name sep">Gone' in page2 and 'class="name sep">Off' in page2 and 'class="name sep">Old' in page2, "show: the rows are back")
    check(page2.count(">Removed<") == 2 and page2.count(">Disabled<") == 1 and "Showing 3 removed or disabled indexers." in page2 and "days=30&amp;source=sonarr&amp;instance=all\">Hide them</a>" in page2,
          "shown rows carry a Removed or Disabled badge instead of a verdict; the hide link keeps the filters")
    check(page2.count('<tr class="dim">') == 3, "shown rows are dimmed")

    # ---- the grab page (the note appears where the grab's own indexer returned nothing at a check)
    def only_other(gid, name):
        db.run("DELETE FROM candidates WHERE probe_id IN (SELECT id FROM probes WHERE grab_id=?)", (gid,))
        db.run("INSERT INTO candidates(probe_id,guid,indexer,title,quality,quality_weight,cf_score,size,age_hours,rejections,is_pack) SELECT id,'x',?,'t','WEBDL-1080p',20,1,1,1.0,'[]',0 FROM probes WHERE grab_id=?", (name, gid))
    db.run("INSERT INTO candidates(probe_id,guid,indexer,title,quality,quality_weight,cf_score,size,age_hours,rejections,is_pack) SELECT id,'y','Off','t','WEBDL-1080p',20,1,1,1.0,'[]',0 FROM probes WHERE grab_id=?", (g1,))
    only_other(g2, "Alive"); only_other(g3, "Alive")
    t = cl.get(f"/grabs/{g2}").text
    check("returned nothing at this check" in t and "It is currently removed from Radarr/Sonarr, which may be why." in t, "grab page: the note says the indexer is currently removed")
    t = cl.get(f"/grabs/{g3}").text
    check("It is currently disabled in Radarr/Sonarr, which may be why." in t, "grab page: the note says the indexer is currently disabled")
    only_other(g1, "Gone")
    t = cl.get(f"/grabs/{g1}").text
    check("returned nothing at this check" in t and "It is currently" not in t, "grab page: no 'currently' for an active indexer")

    # ---- coming back
    indexers.sync_names("sonarr", [entry(1, "Alive"), entry(2, "Gone"), entry(3, "Off")])
    check(state("Gone") == "active" and state("Off") == "active" and hidden("Gone") is False, "removed then added again under the same name: active at once, history intact")
    page = cl.get("/").text
    check('class="name sep">Gone' in page and 'class="name sep">Off' in page, "and its row is back on the page")
    check(db.row("SELECT last_active FROM indexer_status WHERE instance='sonarr' AND name='Gone'")["last_active"] > ago(1), "its last-active time is refreshed")

    # ---- safety rules
    set_first("sonarr", 10)
    indexers.sync_names("sonarr", [entry(9, "Completely Different"), entry(10, "Other Names")])
    check(indexers.activity() == {}, "if no name in the history matches the live list, nothing is judged (the spellings may differ)")
    check("removed or disabled" not in cl.get("/").text and ">Removed<" not in cl.get("/?show=inactive").text, "...and nothing is hidden or badged then")
    indexers.sync_names("sonarr", [entry(1, "Alive"), entry(3, "Off")])
    db.run("INSERT OR REPLACE INTO instances(slot,app,name,url,api_key,enabled) VALUES('radarr','radarr','Movies','http://y','k',1)")
    check(indexers.activity() == {}, "a second enabled instance whose list was never read: nothing is judged")
    indexers.sync_names("radarr", [entry(1, "Alive"), entry(7, "Gone")]); set_first("radarr", 10)
    check(state("Gone") == "active" and state("Alive") == "active", "once both lists are read: a name present in only one instance is active")
    indexers.sync_names("radarr", [entry(1, "Alive")])
    check(state("Gone") == "removed", "gone from every instance: removed")
    db.run("UPDATE instances SET enabled=0 WHERE slot='radarr'")
    indexers.sync_names("sonarr", [entry(1, "Alive")])
    set_status_age("radarr", "Alive", 10); db.run("UPDATE indexer_status SET state='removed' WHERE instance='radarr' AND name='Alive'")
    check(state("Alive") == "active", "an instance that is only paused counts as still having its indexers")
    db.run("UPDATE instances SET removed=1 WHERE slot='radarr'")
    check(state("Alive") == "active", "a removed instance is ignored")

    # ---- a failed list leaves everything as it was
    before = db.rows("SELECT * FROM indexer_status ORDER BY instance,name")
    class Bad:
        app, name = "sonarr", "sonarr"
        def indexers(self): raise RuntimeError("down")
    try:
        store.sync_indexers(Bad()); raised = False
    except RuntimeError:
        raised = True
    check(raised and db.rows("SELECT * FROM indexer_status ORDER BY instance,name") == before, "a failed read changes nothing")

print(f"\n{sum(ok)}/{len(ok)} checks passed"); sys.exit(0 if all(ok) else 1)
