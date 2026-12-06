"""Grab page layout (Top rows first, trophy, show 5 more, Run again in the summary), the 12/24-hour setting, the start page,
and the one-time clean-up of 0.7.0's false "failing" marks."""
import json, os, re, sqlite3, sys, tempfile
ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
sys.path.insert(0, ROOT)
os.environ["DATA_DIR"] = tempfile.mkdtemp()
ok = []
def check(c, msg):
    ok.append(bool(c)); print(("PASS " if c else "FAIL ") + msg)
from urllib.parse import urlencode
from app import config as cfg, db, main, settings, store
from fastapi.testclient import TestClient

FORM = {"content-type": "application/x-www-form-urlencoded"}
def post(cl, path, **kw): return cl.post(path, content=urlencode(kw), headers=FORM)
cfg.OFFSETS = [("5m", 300), ("24h", 86400)]
now = store.iso(store.now())

with TestClient(main.app, follow_redirects=False) as cl:
    __import__("app.worker", fromlist=["stop"]).stop.set()
    post(cl, "/setup", password="longenough1", again="longenough1")
    db.run("INSERT OR REPLACE INTO instances(slot,app,name,url,api_key,enabled) VALUES('sonarr','sonarr','TV','http://x','k',1)")
    main.CLIENTS["sonarr"] = object()
    gid = db.run("INSERT INTO grabs(source,instance,media_id,media_title,download_id,release_title,indexer,cf_score,grabbed_at,outcome,kind) "
                 "VALUES('sonarr','sonarr',1,'Show S01E01','d1','x','Win',1,?, 'imported','single')", (now,)).lastrowid
    pid = db.run("INSERT INTO probes(grab_id,label,due_at,ran_at,status) VALUES(?, '24h',?,?, 'done')", (gid, now, now)).lastrowid
    def cand(ix, title, cf):
        db.run("INSERT INTO candidates(probe_id,guid,indexer,title,quality,quality_weight,cf_score,size,age_hours,rejections,is_pack) VALUES(?,?,?,?,?,?,?,?,?,?,0)",
               (pid, ix + title, ix, title, "WEBDL-1080p", 20, cf, 1, 1.0, "[]"))
    for i in range(8):
        cand(f"Low{i}", f"Rel.Low{i}", 10 + i)          # inserted first, ranked below the winner
    cand("Win", "Rel.Best", 500)

    # ---- Top first, trophy, only 5 others
    t = cl.get(f"/grabs/{gid}").text
    rels = re.findall(r'<span class="lbl">Release</span>([^<]+)', t)
    check(rels and rels[0] == "Rel.Best", f"the Top row comes first: {rels[:2]}")
    check(t.count('<span class="trophy"') == 1 and "Rel.Best" in t.split('<span class="trophy"')[1][:600], "the decisive row has the trophy")
    check('<svg class="ic ic-trophy ic12"' in t, "0.8.1: the trophy is drawn at the size of the Top text")
    check(len(re.findall(r'<tr class="[^"]*more[^"]*" hidden>', t)) == 3, "8 other rows: 5 shown, 3 hidden")
    check("Show all 9 results (3 more)" in t and 'href="?show=24h#check-24h"' in t, "a Show all link, which works without script")
    t2 = cl.get(f"/grabs/{gid}?show=24h").text
    check(not re.search(r'<tr class="[^"]*more', t2) and "Show all" not in t2, "?show=24h lists every row")
    cand("Win2", "Rel.Best2", 500)                      # now two indexers share the top: no trophy
    t = cl.get(f"/grabs/{gid}").text
    check('<span class="trophy"' not in t and t.count('<span class="tag pri">Top</span>') == 2, "a shared top rank has Top tags but no trophy")

    # ---- issue #17: Run again in the summary, with a confirmation
    summary = t.split('id="sum-h"')[1].split("</section>")[0]
    check('action="/grabs/%d/recheck"' % gid in summary and 'aria-label="Run the 24h check again"' in summary, "the Check summary has a Run again button")
    btn = summary.split('aria-label="Run the 24h check again"')[1].split("</button>")[0]
    check("<span>" not in btn and 'title="Run again' in summary, "0.8.1: it is an icon only, with a tooltip")
    check(t.count("data-confirm=") == 1 and t.count('action="/grabs/%d/recheck"' % gid) == 1, "it asks for confirmation, and it is the only Run again button on the page")
    check("Run check again" not in t, "0.8.1: the button in the check section is gone")
    db.run("UPDATE probes SET rerun_requested=? WHERE id=?", (now, pid))
    summary = cl.get(f"/grabs/{gid}").text.split('id="sum-h"')[1].split("</section>")[0]
    check("queued to run again" in summary and "check again" not in summary, "a queued rerun shows in the summary instead of the button")
    db.run("UPDATE probes SET rerun_requested=NULL WHERE id=?", (pid,))

    # ---- 12/24-hour time
    db.run("UPDATE grabs SET grabbed_at='2026-12-04T20:05:00Z' WHERE id=?", (gid,))
    settings.put("tz", "UTC"); settings.apply()
    check("2026-12-04 20:05" in cl.get(f"/grabs/{gid}").text and store.local("2026-12-04T08:05:00Z") == "2026-12-04 08:05", "24-hour by default, as before")
    r = post(cl, "/settings", section="display", tz="UTC", time_format="12h", start_page="indexers")
    check(r.status_code == 303 and settings.get("time_format") == "12h", "12-hour saves from the Display section")
    check("2026-12-04 8:05 PM" in cl.get(f"/grabs/{gid}").text, "the grab page shows 12-hour time")
    check(store.local("2026-12-04T00:30:00Z") == "2026-12-04 12:30 AM" and store.local("2026-12-04T12:00:00Z") == "2026-12-04 12:00 PM", "midnight and noon")
    r = post(cl, "/settings", section="display", tz="UTC", time_format="13h", start_page="indexers")
    check(r.status_code == 400 and settings.get("time_format") == "12h", "a bad value is refused")
    r = post(cl, "/settings", section="display", tz="UTC")
    check(r.status_code == 303 and settings.get("time_format") == "12h", "a post without the field keeps the stored value")
    post(cl, "/settings", section="display", tz="UTC", time_format="24h", start_page="indexers")

    # ---- issue #20: start page
    r = cl.get("/")
    check(r.status_code == 200 and 'aria-current="page">Indexers' in r.text, "default: / is the Indexers page, as before")
    check(cl.get("/indexers").status_code == 200, "/indexers is the Indexers page too")
    check('href="/indexers"' in r.text, "the Indexers link points to /indexers")
    r = post(cl, "/settings", section="display", tz="UTC", time_format="24h", start_page="grabs")
    check(r.status_code == 303 and settings.get("start_page") == "grabs", "start page saves")
    r = cl.get("/")
    check(r.status_code == 302 and r.headers["location"] == "/grabs", "/ opens Grabs")
    check(cl.get("/indexers").status_code == 200 and cl.get("/?days=30").status_code == 200, "Indexers and filtered / links still show Indexers")
    r = post(cl, "/settings", section="display", tz="UTC", start_page="settings")
    check(r.status_code == 400 and settings.get("start_page") == "grabs", "an unknown start page is refused")
    post(cl, "/settings", section="display", tz="UTC", start_page="redundancy")
    check(cl.get("/").headers.get("location") == "/redundancy", "/ opens Redundancy")
    check("start_page" not in cl.get("/wizard/timezone").text, "the setup guide does not ask for it")

# ---- 0.7.0 flagged indexers that returned results as failing: the upgrade clears those marks
c = sqlite3.connect(os.path.join(os.environ["DATA_DIR"], "indexwatch.db"))
c.execute("INSERT INTO probe_lineup(probe_id,instance,name,state) VALUES(?, 'sonarr', 'Win', 'failing')", (pid,))
c.execute("INSERT INTO probe_lineup(probe_id,instance,name,state) VALUES(?, 'sonarr', 'Silent', 'failing')", (pid,))
c.commit(); db._migrate(c)
st = dict(c.execute("SELECT name, state FROM probe_lineup WHERE probe_id=?", (pid,)).fetchall())
check(st == {"Win": "active", "Silent": "failing"}, f"the mark is cleared only where the indexer returned results: {st}")
print(f"{sum(ok)}/{len(ok)} checks passed"); sys.exit(0 if all(ok) else 1)
