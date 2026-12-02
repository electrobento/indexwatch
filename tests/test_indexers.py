"""Merging indexers by hand, the names a merge keeps mapping, and the rename hint (which never changes data on its own)."""
import os, sys, tempfile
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
now = store.iso(store.now())
def post(cl, path, **kw): return cl.post(path, content=urlencode(kw), headers=FORM)
def grab(title, indexer, cands):
    gid = db.run("INSERT INTO grabs(source,instance,media_id,media_title,download_id,release_title,indexer,cf_score,grabbed_at,outcome,kind) VALUES('sonarr','sonarr',?,?,?,?,?,?,?,'imported','single')",
                 (abs(hash(title)) % 10000, title, "d" + title, title + ".rel", indexer, 100, now)).lastrowid
    pid = db.run("INSERT INTO probes(grab_id,label,due_at,ran_at,status) VALUES(?, '24h',?,?, 'done')", (gid, now, now)).lastrowid
    for ix, cf in cands:
        db.run("INSERT INTO candidates(probe_id,guid,indexer,title,quality,quality_weight,cf_score,size,age_hours,rejections,is_pack) VALUES(?,?,?,?,?,?,?,?,?,?,0)",
               (pid, ix + title, ix, title, "WEBDL-1080p", 20, cf, 1, 1.0, "[]"))
    return gid
class Fake:
    """Stands in for a Radarr/Sonarr client."""
    app, name = "sonarr", "sonarr"
    def __init__(self, items): self.items = items
    def indexers(self):
        if isinstance(self.items, Exception): raise self.items
        return self.items
    def releases(self, media_id): return [{"guid": "g1", "indexer": "Old Spelling", "title": "t", "quality": {"quality": {"name": "WEBDL-1080p"}}, "qualityWeight": 20, "customFormatScore": 1, "size": 1}]

with TestClient(main.app, follow_redirects=False) as cl:
    post(cl, "/setup", password="longenough1", again="longenough1")
    db.run("INSERT OR REPLACE INTO instances(slot,app,name,url,api_key,enabled) VALUES('sonarr','sonarr','TV','http://x','k',0)")
    main.CLIENTS["sonarr"] = object()
    a = grab("Alpha", "Tabula-Rasa", [("Tabula-Rasa", 100), ("NzbNoob", 50)])
    b = grab("Bravo", "Tabula Rasa", [("Tabula Rasa", 100), ("NzbNoob", 50)])
    c = grab("Charlie", "NzbNoob", [("NzbNoob", 10)])

    # ---- what can be merged
    check(indexers.data_names() == ["NzbNoob", "Tabula Rasa", "Tabula-Rasa"], f"names with data: {indexers.data_names()}")
    check(indexers.counts("Tabula-Rasa") == {"grabs": 1, "candidates": 1}, "counts for the confirmation text")
    check(indexers.check_merge("Tabula-Rasa", "Tabula-Rasa"), "refused: into itself")
    check(indexers.check_merge("Ghost", "NzbNoob"), "refused: nothing recorded under that name")
    check(indexers.check_merge("Tabula-Rasa", "Never Heard Of It"), "refused: a target IndexWatch does not know")
    check(indexers.check_merge("(unknown)", "NzbNoob") and indexers.check_merge("Tabula-Rasa", ""), "refused: unknown or empty names")
    check(indexers.check_merge("Tabula-Rasa", "Tabula Rasa") is None, "allowed: two known names")

    # ---- the page and its guards
    page = cl.get("/").text
    check("Merge into" not in page and "merge?old=" not in page and 'href="/indexers/merge">Merge two indexers</a>' in page, "Indexers page: no link on the rows, one note linking to the merge page")
    check("About these numbers" in page and "two different time spans" not in page and "Merged names" not in page, "Indexers page: the callout is retitled and carries no merged-names list")
    t = cl.get("/indexers/merge").text
    check('name="old"' in t and 'name="to"' in t and ">Tabula-Rasa (1 grab)<" in t and ">NzbNoob (1 grab)<" in t and "(unknown)" not in t, "pick step: From and To dropdowns, each name with its grab count")
    t = cl.get("/indexers/merge?old=Tabula-Rasa&to=Tabula+Rasa").text
    check("1 grab and 1 check result" in t and "<strong class=\"mono\">Tabula Rasa</strong>" in t and "cannot be undone automatically" in t and 'name="confirm"' in t,
          "confirm step: both names, what will move, the warning and the box")
    t = cl.get("/indexers/merge?old=Tabula-Rasa&to=Tabula+Rasa&back=1").text
    check('<option value="Tabula-Rasa" selected>' in t and '<option value="Tabula Rasa" selected>' in t and 'name="confirm"' not in t, "Back returns to the pick step with both names still chosen")
    t = cl.get("/indexers/merge?old=Tabula-Rasa").text
    check('<option value="Tabula-Rasa" selected>' in t and "role=\"alert\"" not in t, "only a From in the link: pick step with it chosen, no error")
    for q, word in (("old=Ghost&to=NzbNoob", "nothing recorded"), ("old=Tabula-Rasa&to=Tabula-Rasa", "different indexer"), ("old=(unknown)&to=NzbNoob", "Choose two"), ("old=Tabula-Rasa&to=Nope", "not an indexer IndexWatch knows")):
        r = cl.get("/indexers/merge?" + q)
        check(r.status_code == 400 and word in r.text and 'name="confirm"' not in r.text, f"a link with a bad pair ({q}) shows the pick step with a message")
    r = post(cl, "/indexers/merge", old="Tabula-Rasa", to="Tabula Rasa")
    check(r.status_code == 400 and "Tick the box" in r.text and 'name="confirm"' in r.text and db.row("SELECT count(*) n FROM grabs WHERE indexer='Tabula-Rasa'")["n"] == 1, "no confirmation: refused, nothing changed")
    r = post(cl, "/indexers/merge", old="Tabula-Rasa", to="Tabula-Rasa", confirm="1")
    check(r.status_code == 400 and "different indexer" in r.text, "merge into itself: refused with a message")
    r = post(cl, "/indexers/merge", old="Tabula-Rasa", to="Nope", confirm="1")
    check(r.status_code == 400 and "not an indexer IndexWatch knows" in r.text, "merge into an unknown name: refused with a message")

    # ---- the merge
    before = {r["indexer"]: r for r in analysis.build_report(90, "all", "all")["indexers"]}
    r = post(cl, "/indexers/merge", old="Tabula-Rasa", to="Tabula Rasa", confirm="1")
    check(r.status_code == 303 and r.headers["location"].startswith("/?merged=Tabula-Rasa&to=Tabula+Rasa&g=1&k=1"), "merge redirects to the Indexers page with the result")
    after = {r["indexer"]: r for r in analysis.build_report(90, "all", "all")["indexers"]}
    check("Tabula-Rasa" not in after and after["Tabula Rasa"]["grabs"] == before["Tabula-Rasa"]["grabs"] + before["Tabula Rasa"]["grabs"] == 2, "history is one row now: 2 grabs under the kept name")
    check(db.row("SELECT count(*) n FROM candidates WHERE indexer='Tabula-Rasa'")["n"] == 0 and db.row("SELECT count(*) n FROM grabs")["n"] == 3, "every check result moved, no grab deleted")
    page = cl.get(r.headers["location"]).text
    check("Merged “Tabula-Rasa” into “Tabula Rasa”: 1 grab and 1 check result moved." in page, "the page confirms what moved")
    check("Merged names" not in page, "the Indexers page does not list merged names")
    t = cl.get("/indexers/merge").text
    check("Merged names (1)" in t and "Stop mapping" in t and "Tabula-Rasa</span> &rarr; <span class=\"mono\">Tabula Rasa" in t, "the merge page lists the merged name, with a way to stop mapping it")
    check(indexers.canon("Tabula-Rasa") == "Tabula Rasa" and indexers.canon("NzbNoob") == "NzbNoob" and indexers.canon(None) is None, "the pairing is remembered")

    # ---- later data under the old name follows the merge
    gid, _, created = store.upsert_grab({"source": "sonarr", "instance": "sonarr", "media_id": 5, "media_title": "Delta", "download_id": "dd", "release_title": "Delta.rel",
                                         "indexer": "Tabula-Rasa", "grabbed_at": now, "kind": "single"})
    check(created and db.row("SELECT indexer FROM grabs WHERE id=?", (gid,))["indexer"] == "Tabula Rasa", "a new grab reported under the old name is recorded under the new one")
    pid = db.run("INSERT INTO probes(grab_id,label,due_at) VALUES(?, '5m',?)", (gid, now)).lastrowid
    db.run("INSERT INTO indexer_alias(old,new,merged_at) VALUES('Old Spelling','NzbNoob',?)", (now,))
    store.run_probe(Fake([]), {"id": pid, "label": "5m", "attempts": 0, "media_id": 5})
    check(db.row("SELECT indexer FROM candidates WHERE probe_id=?", (pid,))["indexer"] == "NzbNoob", "a check result under the old name is recorded under the new one")

    # ---- chains and going back
    indexers.merge("NzbNoob", "Tabula Rasa")
    check(indexers.canon("Old Spelling") == "Tabula Rasa" and indexers.canon("NzbNoob") == "Tabula Rasa", "merging a merged name again: the earlier names follow along")
    indexers.merge("Tabula Rasa", "Tabula-Rasa")
    check(indexers.canon("Tabula Rasa") == "Tabula-Rasa" and indexers.canon("Tabula-Rasa") == "Tabula-Rasa" and indexers.canon("Old Spelling") == "Tabula-Rasa",
          "merging back the other way leaves no loop; every old name leads to the live one")
    check(all(a["old"] != a["new"] for a in indexers.aliases()), "no name maps to itself")
    r = post(cl, "/indexers/alias/forget", old="Old Spelling")
    check(r.status_code == 303 and r.headers["location"] == "/indexers/merge#merged-names" and indexers.canon("Old Spelling") == "Old Spelling" and db.row("SELECT count(*) n FROM grabs WHERE indexer='Old Spelling'")["n"] == 0, "stop mapping: later rows keep the old name, nothing already merged is split")

    # ---- rename hints
    for t_ in ("candidates", "probes", "grabs", "indexer_alias", "indexer_seen", "indexer_hint"):
        db.run(f"DELETE FROM {t_}")
    cl_a = Fake([{"id": 75, "name": "Tabula-Rasa"}, {"id": 76, "name": "altHUB"}])
    indexers.sync_names("sonarr", cl_a.indexers())
    check(indexers.open_hints() == [] and db.row("SELECT count(*) n FROM indexer_seen")["n"] == 2, "the first reading only remembers names; no hint")
    indexers.sync_names("sonarr", [{"id": 75, "name": "Tabula-Rasa"}])
    check(indexers.open_hints() == [], "unchanged names: still no hint")
    indexers.sync_names("sonarr", [{"id": 75, "name": "Tabula Rasa"}, {"id": "x", "name": "bad id"}, {"id": 9, "name": ""}, {"name": "no id"}, {"id": True, "name": "bool"}])
    h = indexers.open_hints()
    check(len(h) == 0, "the old name has no data, so there is nothing to merge: no hint")
    # put data back under an old name, then rename again
    grab("Echo", "Old Name", [("Old Name", 5)])
    indexers.sync_names("sonarr", [{"id": 80, "name": "Old Name"}])
    indexers.sync_names("sonarr", [{"id": 80, "name": "New Name"}])
    h = indexers.open_hints()
    check(len(h) == 1 and h[0]["old_name"] == "Old Name" and h[0]["new_name"] == "New Name" and h[0]["counts"] == {"grabs": 1, "candidates": 1} and h[0]["instance_name"] == "TV",
          "a known id under a new name, with data under the old name: one hint")
    check(db.row("SELECT count(*) n FROM grabs WHERE indexer='Old Name'")["n"] == 1 and db.row("SELECT count(*) n FROM grabs WHERE indexer='New Name'")["n"] == 0, "the hint changed no data")
    page = cl.get("/").text
    check("now reports an indexer as &ldquo;New Name&rdquo; that it used to call &ldquo;Old Name&rdquo;" in page and "If you replaced it with a different indexer, ignore this" in page and
          "/indexers/merge?old=Old+Name&amp;to=New+Name" in page and "Not a rename" in page, "Indexers page shows the hint with a link to the prefilled merge and a way to dismiss it")
    t = cl.get("/indexers/merge?old=Old+Name&to=New+Name").text
    check("<strong class=\"mono\">New Name</strong>" in t and 'name="confirm"' in t, "the hint's link opens the confirm step with both names filled in (still needs the confirmation)")
    # the same id turning up as something else entirely (an id that was reused) is only a suggestion the owner can ignore
    indexers.sync_names("sonarr", [{"id": 80, "name": "Something Else"}])
    h = indexers.open_hints()
    check(len(h) == 1 and h[0]["new_name"] == "Something Else" and db.row("SELECT count(*) n FROM grabs WHERE indexer='Old Name'")["n"] == 1, "an id that changes again: the hint follows the current name; data untouched")
    indexers.sync_names("sonarr", [{"id": 80, "name": "Old Name"}])
    check(indexers.open_hints() == [], "renamed back: the earlier hint is gone")
    indexers.sync_names("sonarr", [{"id": 80, "name": "New Name"}])
    hid = indexers.open_hints()[0]["id"]
    r = post(cl, "/indexers/hint/dismiss", id=str(hid))
    check(r.status_code == 303 and indexers.open_hints() == [] and "now reports an indexer" not in cl.get("/").text, "Not a rename: the hint is gone and stays gone")
    indexers.sync_names("sonarr", [{"id": 80, "name": "Old Name"}]); indexers.sync_names("sonarr", [{"id": 80, "name": "New Name"}])
    check(indexers.open_hints() == [], "a dismissed pair is not suggested again")
    # a hint also disappears when the instance is gone or after merging by hand
    grab("Foxtrot", "Name A", [("Name A", 5)])
    indexers.sync_names("sonarr", [{"id": 90, "name": "Name A"}]); indexers.sync_names("sonarr", [{"id": 90, "name": "Name B"}])
    check(len(indexers.open_hints()) == 1, "another rename: a hint")
    indexers.merge("Name A", "Name B")
    check(indexers.open_hints() == [], "merging by hand clears its hint")
    grab("Golf", "Name C", [("Name C", 5)])
    indexers.sync_names("sonarr", [{"id": 91, "name": "Name C"}]); indexers.sync_names("sonarr", [{"id": 91, "name": "Name D"}])
    db.run("UPDATE instances SET removed=1")
    check(indexers.open_hints() == [], "no hint for an instance that was removed")
    db.run("UPDATE instances SET removed=0")
    check(len(indexers.open_hints()) == 1, "...and it is back when the instance is")

    # ---- a rename after a merge target that has no data yet: the new name is a valid target (merge first, data follows)
    check("Name D" in indexers.targets("Name C"), "a name Radarr/Sonarr reports now is a merge target even before it has data")
    indexers.merge("Name C", "Name D")
    check(db.row("SELECT count(*) n FROM grabs WHERE indexer='Name D'")["n"] == 1 and indexers.canon("Name C") == "Name D", "merged into a name that had no data yet")

    # ---- reading the list fails: nothing is stored, the error reaches the caller (the worker logs it and carries on)
    try:
        store.sync_indexers(Fake(RuntimeError("down"))); raised = False
    except RuntimeError:
        raised = True
    check(raised, "a failing indexer list raises to the caller, which treats it as non-fatal")
    store.sync_indexers(Fake([{"id": 200, "name": "Fresh"}]))
    check(db.row("SELECT name FROM indexer_seen WHERE instance='sonarr' AND ext_id=200")["name"] == "Fresh", "store.sync_indexers records names for the client's slot")

    # ---- one check only (the early check left empty): no duplicate early column
    from app import config as cfg
    cfg.OFFSETS = [("5m", 300), ("24h", 86400)]
    t2 = cl.get("/").text
    cfg.OFFSETS = [("24h", 86400)]
    t1 = cl.get("/").text
    check(analysis.build_report(90, "all", "all")["single"] is True and t2.count("Decisive (") > t1.count("Decisive ("), "one check: the Indexers page drops the duplicate early column")
    check('colspan="4" class="sep">Re-checks' in t1 and 'colspan="5" class="sep">Re-checks' in t2, "one check: the Re-checks heading spans four columns instead of five")
    check(" at the 24h check)" in t1 and "5m check" not in t1, "one check: the explanation mentions only the final check")

print(f"\n{sum(ok)}/{len(ok)} checks passed"); sys.exit(0 if all(ok) else 1)
