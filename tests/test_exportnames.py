"""Exports are anonymous by default. Names are included only when asked for, for that one download."""
import csv, io, json, os, sys, tempfile, zipfile
ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
sys.path.insert(0, ROOT)
os.environ["DATA_DIR"] = tempfile.mkdtemp()
ok = []
def check(c, msg):
    ok.append(bool(c)); print(("PASS " if c else "FAIL ") + msg)
from urllib.parse import urlencode
from app import db, export, main, store
from fastapi.testclient import TestClient

FORM = {"content-type": "application/x-www-form-urlencoded"}
now = store.iso(store.now())
SHOW, REL, REJ = "Zebra Quokka (2026)", "Zebra.Quokka.MOVIE.2026.2160p-GroupXyzzy", "Blocklisted: Zebra Quokka"
rows = lambda t: list(csv.DictReader(io.StringIO(t)))

with TestClient(main.app, follow_redirects=False) as cl:
    cl.post("/setup", content=urlencode({"password": "longenough1", "again": "longenough1"}), headers=FORM)
    db.run("INSERT OR REPLACE INTO instances(slot,app,name,url,api_key,enabled) VALUES('radarr','radarr','Movies','http://x','k',1)")
    db.run("INSERT INTO grabs(source,instance,media_id,media_title,download_id,release_title,indexer,size,quality,cf_score,"
           "grabbed_at,outcome,outcome_at,kind) VALUES('radarr','radarr',9988776,?, 'DLID-777',?, 'IdxA',18000000000,'WEBDL-2160p',6200,?, 'imported',?, 'single')",
           (SHOW, REL, now, now))
    pid = db.run("INSERT INTO probes(grab_id,label,due_at,ran_at,status) VALUES(1,'24h',?,?, 'done')", (now, now)).lastrowid
    for ix, t, rej in (("IdxA", REL, []), ("IdxB", "Other.Release.2160p", [REJ, "Release in queue already"])):
        db.run("INSERT INTO candidates(probe_id,guid,indexer,title,quality,quality_weight,cf_score,size,age_hours,rejections,is_pack) VALUES(?,?,?,?,?,?,?,?,?,?,0)",
               (pid, "https://x/SECRETGUID99/" + t, ix, t, "WEBDL-2160p", 20, 6200, 18000000000, 2.0, json.dumps(rej)))

    anon = export.build_all(90, "all", "all")
    named = export.build_all(90, "all", "all", with_names=True)
    check(not any(s in "\n".join(anon.values()) for s in (SHOW, REL, REJ)), "default export: no show name, release name or rejection text")
    check(list(rows(anon["grabs.csv"])[0])[:2] == ["grab_id", "app"] and "media_title" not in anon["grabs.csv"], "default grabs.csv has no name columns")
    g, c = rows(named["grabs.csv"]), rows(named["candidates.csv"])
    check(list(g[0])[:4] == ["grab_id", "media_title", "release_title", "app"] and g[0]["media_title"] == SHOW and g[0]["release_title"] == REL,
          "with names: grabs.csv gets media_title and release_title right after grab_id")
    check(list(c[0])[:3] == ["grab_id", "release_title", "app"] and list(c[0])[-1] == "rejections"
          and {x["release_title"] for x in c} == {REL, "Other.Release.2160p"}, "with names: candidates.csv gets release_title and rejections")
    b = [x for x in c if x["indexer"] == "IdxB"][0]
    check(b["rejections"] == REJ + " | Release in queue already" and b["rejection_classes"] == "blocklisted|library_state", "full rejection text next to the categories")
    check(not any(s in "\n".join(named.values()) for s in ("SECRETGUID99", "DLID-777", "9988776")), "even with names: no GUIDs, download ids or media ids")
    # every other column is identical, so analysis is unaffected
    strip = lambda rs, drop: [{k: v for k, v in r.items() if k not in drop} for r in rs]
    check(strip(g, ("media_title", "release_title")) == rows(anon["grabs.csv"]) and strip(c, ("release_title", "rejections")) == rows(anon["candidates.csv"]),
          "all other columns are identical to the anonymous export")
    check("NO titles" in anon["dictionary.txt"] and "NAMES ARE INCLUDED" not in anon["dictionary.txt"] and "deliberately not exported" in anon["dictionary.txt"], "dictionary (default) says no names")
    check("NAMES ARE INCLUDED" in named["dictionary.txt"] and "NO titles" not in named["dictionary.txt"] and "media_title" in named["dictionary.txt"]
          and "deliberately not exported" not in named["dictionary.txt"], "dictionary (names) says names are in, and describes the extra columns")

    # the web layer
    r = cl.get("/export/grabs.csv")
    check(SHOW not in r.text and "-with-names" not in r.headers["content-disposition"], "download: anonymous unless asked")
    for v in ("0", "true", "yes", ""):
        check(SHOW not in cl.get("/export/grabs.csv?names=" + v).text, f"download: names={v!r} is not a yes")
    r = cl.get("/export/grabs.csv?names=1")
    check(SHOW in r.text and "-with-names-grabs.csv" in r.headers["content-disposition"], "download: names=1 includes names and says so in the file name")
    z = zipfile.ZipFile(io.BytesIO(cl.get("/export/all.zip?names=1").content))
    check(SHOW in z.read("grabs.csv").decode() and "NAMES ARE INCLUDED" in z.read("dictionary.txt").decode(), "the zip follows the same choice")
    z0 = zipfile.ZipFile(io.BytesIO(cl.get("/export/all.zip").content))
    check(SHOW not in z0.read("grabs.csv").decode(), "the zip is anonymous by default")
    p = cl.get("/export").text
    check('name="names"' in p and 'name="names" value="1" checked' not in p and "These downloads include names" not in p and "names=1" not in p, "page: the box starts unticked, no warning, links anonymous")
    p = cl.get("/export?names=1").text
    check('value="1" checked' in p and "These downloads include names" in p and p.count("names=1") >= 5, "page: ticked shows a warning and every download link carries names=1")
    check("names=1" not in cl.get("/export?names=0").text, "page: anything but 1 is unticked")
    check(cl.get("/api/redundancy.json").status_code == 200 and SHOW not in cl.get("/api/redundancy.json?names=1").text, "redundancy JSON stays anonymous whatever is asked")
print(f"{sum(ok)}/{len(ok)} checks passed"); sys.exit(0 if all(ok) else 1)
