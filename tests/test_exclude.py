"""Manual exclusion of a grab, and the neutral warning when a grab's own indexer returned nothing."""
import io, json, os, re, sqlite3, sys, tempfile, zipfile
ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
sys.path.insert(0, ROOT)
D = tempfile.mkdtemp(); os.environ["DATA_DIR"] = D
ok = []
def check(c, msg):
    ok.append(bool(c)); print(("PASS " if c else "FAIL ") + msg)
from urllib.parse import urlencode
from app import analysis, db, export, main, store
from fastapi.testclient import TestClient

FORM = {"content-type": "application/x-www-form-urlencoded"}
now = store.iso(store.now())
def grab(title, indexer, cands, label="24h", outcome="imported"):
    gid = db.run("INSERT INTO grabs(source,instance,media_id,media_title,download_id,release_title,indexer,cf_score,grabbed_at,outcome,kind) VALUES('sonarr','sonarr',?,?,?,?,?,?,?,?,'single')",
                 (hash(title) % 10000, title, "d" + title, title + ".rel", indexer, 100, now, outcome)).lastrowid
    pid = db.run("INSERT INTO probes(grab_id,label,due_at,ran_at,status) VALUES(?,?,?,?, 'done')", (gid, label, now, now)).lastrowid
    for ix, t, cf in cands:
        db.run("INSERT INTO candidates(probe_id,guid,indexer,title,quality,quality_weight,cf_score,size,age_hours,rejections,is_pack) VALUES(?,?,?,?,?,?,?,?,?,?,0)",
               (pid, ix + t, ix, t, "WEBDL-1080p", 20, cf, 1, 1.0, "[]"))
    return gid

with TestClient(main.app, follow_redirects=False) as cl:
    cl.post("/setup", content=urlencode({"password": "longenough1", "again": "longenough1"}), headers=FORM)
    db.run("INSERT OR REPLACE INTO instances(slot,app,name,url,api_key,enabled) VALUES('sonarr','sonarr','TV','http://x','k',0)")
    main.CLIENTS["sonarr"] = object()      # the dashboard only shows its table when an instance is configured
    a = grab("Alpha", "Treasure", [("Treasure", "Alpha.rel", 100), ("NzbNoob", "Alpha.rel", 100)])
    # the reported case: grabbed from Treasure, but only NzbNoob answered at the check
    b = grab("Bravo", "Treasure", [("NzbNoob", "Bravo.other", 0)])
    c = grab("Charlie", "Treasure", [("Treasure", "Charlie.rel", 50), ("NzbNoob", "Charlie.rel", 10)])

    rep = lambda: {r["indexer"]: r for r in analysis.build_report(90, "all", "all")["indexers"]}
    r0 = rep()
    check(r0["NzbNoob"]["decisive_final"] == 1 and analysis.build_report(90, "all", "all")["n_grabs"] == 3 and analysis.build_report(90, "all", "all")["n_excluded"] == 0,
          "before: NzbNoob is credited as decisive for Bravo (the reported situation), 3 grabs counted")

    # ---- the neutral warning
    t = cl.get(f"/grabs/{b}").text
    check("Treasure supplied this grab but returned nothing at this check" in t and "The result below still counts" in t and "Note: Treasure returned nothing" in t,
          "warning: shown when the grab's own indexer returned nothing")
    check("Decisive: <b>NzbNoob</b>" in t, "warning: it is only a warning, the verdict line is unchanged")
    check("returned nothing" not in cl.get(f"/grabs/{a}").text and "returned nothing" not in cl.get(f"/grabs/{c}").text, "warning: not shown when the indexer did return results")
    e = grab("Echo", "Brand New Indexer", [("NzbNoob", "Echo.rel", 5)])
    check("returned nothing" not in cl.get(f"/grabs/{e}").text, "warning: not shown for an indexer name never seen in any result (could be a spelling difference)")
    f_ = grab("Foxtrot", "Treasure", [], label="24h")
    check("Treasure supplied this grab but returned nothing" in cl.get(f"/grabs/{f_}").text, "warning: also shown when the check found nothing at all")
    pend = db.run("INSERT INTO grabs(source,instance,media_id,media_title,download_id,release_title,indexer,cf_score,grabbed_at,outcome,kind) VALUES('sonarr','sonarr',77,'Pending','dp','p.rel','Treasure',1,?, 'pending','single')", (now,)).lastrowid
    db.run("INSERT INTO probes(grab_id,label,due_at,status) VALUES(?, '24h',?, 'scheduled')", (pend, now))
    check("returned nothing" not in cl.get(f"/grabs/{pend}").text, "warning: not shown for a check that has not run")
    for gid in (e, f_, pend):
        db.run("DELETE FROM candidates WHERE probe_id IN (SELECT id FROM probes WHERE grab_id=?)", (gid,)); db.run("DELETE FROM probes WHERE grab_id=?", (gid,)); db.run("DELETE FROM grabs WHERE id=?", (gid,))

    # ---- exclusion
    t = cl.get(f"/grabs/{b}").text
    check('action="/grabs/%d/exclude"' % b in t and 'name="excluded" value="1"' in t and "Exclude from statistics" in t and "exclude this grab from statistics" in t, "grab page: exclude button, and the warning links to it")
    r = cl.post(f"/grabs/{b}/exclude", content=urlencode({"excluded": "1"}), headers=FORM)
    check(r.status_code == 303 and r.headers["location"] == f"/grabs/{b}#exclude", "excluding redirects back to the grab")
    check(db.row("SELECT excluded FROM grabs WHERE id=?", (b,))["excluded"] == 1 and db.row("SELECT COUNT(*) n FROM grabs")["n"] == 3, "stored as a flag, nothing deleted")
    rp = analysis.build_report(90, "all", "all"); r1 = {x["indexer"]: x for x in rp["indexers"]}
    check(rp["n_grabs"] == 2 and rp["n_excluded"] == 1 and r1["NzbNoob"]["decisive_final"] == 0 and r1["Treasure"]["decisive_final"] == 1,
          "statistics: Bravo is gone, so NzbNoob is no longer decisive and the real wins remain; n_excluded = 1")
    check(sum(x["grabs"] for x in rp["indexers"]) == 2, "the grab counts everywhere: totals per indexer fall too")
    t = cl.get("/").text
    check("1 grab you excluded is not counted anywhere" in t and "counted=excluded" in t, "Indexers page: says one grab is excluded and links to it")
    t = cl.get(f"/grabs/{b}").text
    check("This grab is excluded from statistics" in t and "Include in statistics again" in t and 'name="excluded" value="0"' in t, "grab page: shows excluded state and the way back")
    check("/redundancy" and cl.get("/redundancy").status_code == 200 and cl.get("/api/report.json").json()["n_grabs"] == 2, "Redundancy page and the JSON report follow it")
    ex = export.build_all(90, "all", "all")
    check(len(list(__import__("csv").DictReader(io.StringIO(ex["grabs.csv"])))) == 2 and "excluded" in ex["dictionary.txt"], "export: excluded grab not included, and the dictionary says so")
    lst = lambda q="": re.findall(r'/grabs/(\d+)">', cl.get("/grabs" + q).text)
    check(sorted(lst()) == sorted(map(str, (a, b, c))), "Grabs list: shows all grabs by default, including the excluded one")
    check("Excluded from statistics</span>" in cl.get("/grabs").text, "Grabs list: the excluded grab is tagged")
    check(lst("?counted=excluded") == [str(b)] and sorted(lst("?counted=counted")) == sorted(map(str, (a, c))) and sorted(lst("?counted=junk")) == sorted(map(str, (a, b, c))),
          "Grabs list filter: Excluded only, Counted only, and junk values mean all")
    check(str(b) not in lst("?credit=decisive_final&by=NzbNoob&days=90"), "the counts' links never list an excluded grab")
    r = cl.post(f"/grabs/{b}/exclude", content=urlencode({"excluded": "0"}), headers=FORM)
    rp = analysis.build_report(90, "all", "all")
    check(r.status_code == 303 and rp["n_grabs"] == 3 and rp["n_excluded"] == 0 and {x["indexer"]: x for x in rp["indexers"]}["NzbNoob"]["decisive_final"] == 1
          and "exclude" not in cl.get("/").text.split("Hover")[0].lower().replace("excluded from", ""), "including it again restores everything")
    check(cl.post("/grabs/99999/exclude", content=urlencode({"excluded": "1"}), headers=FORM).status_code == 404, "unknown grab: 404")
    check(cl.post(f"/grabs/{a}/exclude", content="", headers=FORM).status_code == 303 and db.row("SELECT excluded FROM grabs WHERE id=?", (a,))["excluded"] == 0, "no value means 'not excluded'")

# ---- an older database gets the column added, with its data intact
p = os.path.join(D, "old.db")
c = sqlite3.connect(p)
c.executescript("CREATE TABLE grabs(id INTEGER PRIMARY KEY AUTOINCREMENT, source TEXT, instance TEXT, media_id INTEGER, media_title TEXT, download_id TEXT, release_title TEXT, indexer TEXT, size INTEGER, quality TEXT, cf_score INTEGER, grabbed_at TEXT NOT NULL, outcome TEXT NOT NULL DEFAULT 'pending', outcome_at TEXT, kind TEXT NOT NULL DEFAULT 'single');"
                "CREATE TABLE instances(slot TEXT PRIMARY KEY, app TEXT, name TEXT); CREATE TABLE settings(k TEXT PRIMARY KEY, v TEXT);"
                "INSERT INTO grabs(source,media_id,media_title,grabbed_at) VALUES('radarr',1,'Old film','2026-11-01T00:00:00+00:00');")
db._migrate(c)
check(c.execute("SELECT excluded FROM grabs").fetchone()[0] == 0 and c.execute("SELECT media_title FROM grabs").fetchone()[0] == "Old film", "an existing database gets the column (default 0) and keeps its grabs")
db._migrate(c); check(True, "running the migration twice is harmless")
print(f"{sum(ok)}/{len(ok)} checks passed"); sys.exit(0 if all(ok) else 1)
