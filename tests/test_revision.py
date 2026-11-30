"""A PROPER/REPACK (quality weight +1) must not outrank a same-quality release with a far higher custom format score."""
import os, sys, tempfile
ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
sys.path.insert(0, ROOT)
os.environ.update({"DATA_DIR": tempfile.mkdtemp()})
ok = []
def check(c, msg):
    ok.append(bool(c)); print(("PASS " if c else "FAIL ") + msg)
from datetime import datetime, timezone
from urllib.parse import urlencode
from app import analysis, db, main, store
from fastapi.testclient import TestClient

FORM = {"content-type": "application/x-www-form-urlencoded"}
base = datetime(2026, 11, 25, 12, 0, tzinfo=timezone.utc)
R = "Bluray-1080p Remux"
def grab(title, cands, label="24h"):
    cur = db.run("INSERT INTO grabs(source,instance,media_id,media_title,download_id,release_title,indexer,cf_score,grabbed_at,outcome,kind) VALUES('sonarr','sonarr',1,?,?,?,?,?,?,'imported','single')",
                 (title, "d1", title + ".x", cands[0][0], cands[0][4], store.iso(base)))
    pr = db.run("INSERT INTO probes(grab_id,label,due_at,status) VALUES(?,?,?,'done')", (cur.lastrowid, label, store.iso(base)))
    for ix, t, q, qw, cf, rej in cands:
        db.run("INSERT INTO candidates(probe_id,guid,indexer,title,quality,quality_weight,cf_score,size,age_hours,rejections,is_pack) VALUES(?,?,?,?,?,?,?,?,?,?,0)",
               (pr.lastrowid, ix + t, ix, t, q, qw, cf, 1, 1.0, rej))
    return cur.lastrowid

with TestClient(main.app, follow_redirects=False) as cl:
    cl.post("/setup", content=urlencode({"password": "longenough1", "again": "longenough1"}), headers=FORM)
    db.run("INSERT OR REPLACE INTO instances(slot,app,name,url,api_key,enabled) VALUES('sonarr','sonarr','TV','http://x','k',1)")
    eq = '["Existing file on disk has a equal or higher Custom Format score: 1650"]'
    g = grab("Show S03E05", [("Slug", "Show.S03E05.Hybrid.REMUX", R, 1301, 1650, "[]"),
                              ("Ninja", "Show.S03E05.PROPER.REMUX", R, 1302, 5, eq)])
    g2 = grab("Other S01E01", [("Ninja", "Other.S01E01.1080p.REMUX", R, 1301, 1600, "[]"),
                                ("Slug", "Other.S01E01.1080p.WEB", "WEBDL-1080p", 1001, 9000, "[]")])
    t = cl.get(f"/grabs/{g}").text
    check("Decisive: <b>Slug</b>, leading by 1645 points" in t, "the +1650 release is decisive over the PROPER at +5, by 1645 points")
    check("ahead on quality" not in t, "no 'ahead on quality' text when both are the same quality")
    check(t.index("Show.S03E05.Hybrid.REMUX") < t.index("Show.S03E05.PROPER.REMUX"), "the table lists the higher score first")
    t2 = cl.get(f"/grabs/{g2}").text
    check("ahead on quality: Bluray-1080p Remux over WEBDL-1080p." in t2, "a real tier difference names both tiers")
    by = {r["indexer"]: r for r in analysis.build_report(90, "all", "all")["indexers"]}
    check(by["Slug"]["decisive_final"] == 1 and by["Ninja"]["decisive_final"] == 1,
          "report: Slug is decisive for the PROPER case and Ninja only for the real tier win (1 each)")
print(f"{sum(ok)}/{len(ok)} checks passed"); sys.exit(0 if all(ok) else 1)
