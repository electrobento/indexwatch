"""Redundancy page: the list of grabs that would have gotten a worse release."""
import os, sys, tempfile, re, json
ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
sys.path.insert(0, ROOT)
os.environ.update({"DATA_DIR": tempfile.mkdtemp()})
ok = []
def check(c, msg):
    ok.append(bool(c)); print(("PASS " if c else "FAIL ") + msg)
from datetime import datetime, timedelta, timezone
from urllib.parse import urlencode
from app import analysis, db, demo, main, settings, store
from fastapi.testclient import TestClient

FORM = {"content-type": "application/x-www-form-urlencoded"}
base = datetime(2026, 11, 20, 12, 0, tzinfo=timezone.utc)
n = 0
def grab(title, cands, outcome="imported", probe="done", days=0):
    """cands: list of (indexer, release title, quality, quality weight, score)"""
    global n; n += 1
    cur = db.run("INSERT INTO grabs(source,instance,media_id,media_title,download_id,release_title,indexer,cf_score,grabbed_at,outcome,kind) VALUES('sonarr','sonarr',?,?,?,?,?,?,?,?,'single')",
                 (n, title, f"d{n}", title + ".x", cands[0][0], cands[0][4], store.iso(base + timedelta(days=days)), outcome))
    pr = db.run("INSERT INTO probes(grab_id,label,due_at,status) VALUES(?,?,?,?)", (cur.lastrowid, "24h", store.iso(base), probe))
    for ix, t, q, qw, cf in cands:
        db.run("INSERT INTO candidates(probe_id,guid,indexer,title,quality,quality_weight,cf_score,size,age_hours,rejections,is_pack) VALUES(?,?,?,?,?,?,?,?,?,?,0)",
               (pr.lastrowid, ix + t, ix, t, q, qw, cf, 1, 1.0, "[]"))
    return cur.lastrowid

with TestClient(main.app, follow_redirects=False) as cl:
    cl.post("/setup", content=urlencode({"password": "longenough1", "again": "longenough1"}), headers=FORM)
    db.run("INSERT OR REPLACE INTO instances(slot,app,name,url,api_key,enabled) VALUES('sonarr','sonarr','TV','http://x','k',1)")
    g_score = grab("Score Show S01E02", [("A", "Score.Show.S01E02.1080p-A", "WEBDL-1080p", 15, 100), ("B", "Score.Show.S01E02.1080p-B", "WEBDL-1080p", 15, 60)], days=1)
    g_qual = grab("Quality Show S01E08", [("A", "Episode.8.Seriesname.1080p", "WEBDL-1080p", 15, 1000), ("B", "Episode.8.Seriesname.720p", "WEBDL-720p", 10, 25)], days=2)
    g_none = grab("Only A S02E01", [("A", "Only.A.S02E01.1080p", "WEBDL-1080p", 15, 50)], days=3)
    grab("Tied S01E01", [("A", "Tied.S01E01.1080p", "WEBDL-1080p", 15, 50), ("C", "Tied.S01E01.1080p", "WEBDL-1080p", 15, 50)], days=4)
    grab("Failed S01E05", [("A", "Failed.S01E05.1080p", "WEBDL-1080p", 15, 50)], outcome="failed", days=5)
    grab("Unchecked S01E06", [("A", "Unchecked.S01E06.1080p", "WEBDL-1080p", 15, 50)], probe="scheduled", days=6)
    grab("Fine S01E07", [("B", "Fine.S01E07.1080p", "WEBDL-1080p", 15, 50), ("A", "Fine.S01E07.1080p", "WEBDL-1080p", 15, 50)], days=7)

    rows = analysis.affected_grabs(90, "all", "all", ["A"])
    check([r["media_title"] for r in rows] == ["Only A S02E01", "Quality Show S01E08", "Score Show S01E02"],
          f"only grabs that lose something are listed, worst first (nothing, then quality, then score): {[r['media_title'] for r in rows]}")
    check(len(rows) == analysis.cost_of_dropping(analysis._final_checks(90, "all", "all"), ["A"])["affected"], "the list has exactly as many grabs as the summary counts")
    q = next(r for r in rows if r["grab_id"] == g_qual)
    check(q["kind"] == "quality" and q["best"] == {"title": "Episode.8.Seriesname.1080p", "quality": "WEBDL-1080p", "score": 1000, "indexers": ["A"]}
          and q["instead"] == {"title": "Episode.8.Seriesname.720p", "quality": "WEBDL-720p", "score": 25, "indexers": ["B"]}, "quality loss: shows the 1080p release (score 1000) and the 720p one (score 25) that would be left")
    s = next(r for r in rows if r["grab_id"] == g_score)
    check(s["kind"] == "score" and s["best"]["score"] == 100 and s["instead"]["score"] == 60 and s["instead"]["indexers"] == ["B"], "score loss: same quality, 100 vs 60 points")
    z = next(r for r in rows if r["grab_id"] == g_none)
    check(z["kind"] == "none" and z["instead"] is None and z["best"]["indexers"] == ["A"], "nothing left: instead is empty")
    check(analysis.affected_grabs(90, "all", "all", ["B"]) == [], "dropping B loses nothing, so the list is empty")
    both = analysis.affected_grabs(90, "all", "all", ["A", "C"])
    check(any(r["media_title"] == "Tied S01E01" and r["kind"] == "none" for r in both), "a tie that only the dropped indexers held shows as lost")

    r = cl.get("/redundancy?drop=A"); t = r.text
    check(r.status_code == 200 and "The 3 grabs that would have gotten a worse release" in t, "page: the heading counts the grabs")
    check("Episode.8.Seriesname.1080p" in t and "score 1000" in t and "Episode.8.Seriesname.720p" in t and "score 25" in t and "lower quality" in t, "page: before and after, with quality and score")
    check("Nothing usable left" in t and "<b>-40</b> points" in t, "page: nothing-left rows and the point difference")
    check(f'href="/grabs/{g_qual}"' in t, "page: each row links to its grab")
    check("The 0 grab" not in cl.get("/redundancy?drop=B").text and 'id="affected"' not in cl.get("/redundancy?drop=B").text and 'id="affected"' not in cl.get("/redundancy").text,
          "no list when nothing would be lost or nothing is ticked")
    j = cl.get("/api/redundancy.json?drop=A").json()
    check(len(j["custom"]["grabs"]) == 3 and j["custom"]["grabs"][0]["kind"] == "none" and j["custom"]["grabs"][1]["best"] == {"quality": "WEBDL-1080p", "score": 1000, "indexers": ["A"]},
          "the JSON includes the list too, with quality, score and indexers")
    check(not any(w in json.dumps(j) for w in ("Seriesname", "Quality Show", "Only A", "Episode.8", "media_title", "grab_id")), "...but no titles, release names or ids, like the exports")
    check("Episode.8" not in cl.get("/export/all.zip").content.decode("latin-1") and "Seriesname" not in cl.get("/export/candidates.csv").text, "exports are unchanged: no titles added")

# paging with a bigger set
d2 = tempfile.mkdtemp(); db._conn.close(); import app.config as cfg; cfg.DATA_DIR = d2; db.init(); demo.seed(); db.run("UPDATE instances SET enabled=0")
with TestClient(main.app, follow_redirects=False) as cl:
    names = sorted({r["indexer"] for r in db.rows("SELECT DISTINCT indexer FROM grabs") if r["indexer"]})
    # demo mode is not on, so sign in first
    cl.post("/setup", content=urlencode({"password": "longenough1", "again": "longenough1"}), headers=FORM)
    q = urlencode([("drop", names[0]), ("drop", names[1])])
    r = cl.get("/redundancy?" + q); t = r.text
    total = int(re.search(r"The (\d+) grabs? that would have gotten", t).group(1))
    check(total > 25 and "Page 1 of" in t and len(re.findall(r'<td class="title"><a href="/grabs/', t)) == 25, f"{total} affected grabs are shown 25 to a page")
    pages = -(-total // 25)
    r2 = cl.get("/redundancy?" + q + f"&page={pages}")
    check(len(re.findall(r'<td class="title"><a href="/grabs/', r2.text)) == total - 25 * (pages - 1) and f"Page {pages} of {pages}" in r2.text, "the last page has the remainder")
    check(cl.get("/redundancy?" + q + "&page=999").status_code == 200 and cl.get("/redundancy?" + q + "&page=-3").status_code == 200, "a page number out of range is clamped, not an error")
    check(f"drop={names[0]}".replace(" ", "+") in t.replace("%20", "+") and "page=2" in t, "pager links keep the ticked indexers")

print(f"{sum(ok)}/{len(ok)} checks passed"); sys.exit(0 if all(ok) else 1)
