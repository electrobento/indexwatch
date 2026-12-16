"""Filters (issues #25 and #26): Save as default and Reset on Indexers and Redundancy, the "All time" window,
the "Check still to run" filter and saved views on the Grabs page."""
import json, os, re, sys, tempfile
ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
sys.path.insert(0, ROOT)
os.environ["DATA_DIR"] = tempfile.mkdtemp()
ok = []
def check(c, msg):
    ok.append(bool(c)); print(("PASS " if c else "FAIL ") + msg)
from datetime import timedelta
from urllib.parse import urlencode
from app import main, db, store, settings, prefs
from fastapi.testclient import TestClient

FORM = {"content-type": "application/x-www-form-urlencoded"}
sel = lambda t: re.search(r'<select name="days"[^>]*>.*?<option value="(\d+)" selected', t, re.S).group(1)
titles = lambda t: re.findall(r'<td class="title"><a href="/grabs/\d+">(.*?)</a>', t)

def add(title, idx, days_ago, probe_status="done", inst="radarr"):
    cur = db.run("INSERT INTO grabs(source,instance,media_id,media_title,download_id,release_title,indexer,cf_score,grabbed_at,outcome) VALUES(?,?,?,?,?,?,?,?,?,?)",
                 ("radarr", inst, abs(hash(title)) % 10**6, title, "d" + title, title + ".2160p", idx, 10, store.iso(store.now() - timedelta(days=days_ago)), "imported"))
    db.run("INSERT INTO probes(grab_id,label,due_at,status) VALUES(?,?,?,?)", (cur.lastrowid, "24h", store.iso(store.now()), probe_status))
    return cur.lastrowid

with TestClient(main.app, follow_redirects=False) as cl:
    cl.post("/setup", content=urlencode({"password": "longenough1", "again": "longenough1"}), headers=FORM)
    add("Old Movie", "IdxA", 500); add("Year Movie", "IdxB", 200); add("New Movie", "IdxA", 3, "scheduled")
    main.CLIENTS["radarr"] = object()      # the Indexers page shows its table once an instance exists (never contacted here)

    # ---- the "All time" window
    t = cl.get("/indexers").text
    check('<option value="3650"' in t and ">all time</option>" in t, "the Window menu ends with All time")
    check(sel(cl.get("/indexers?days=3650").text) == "3650", "All time can be picked on Indexers")
    t = cl.get("/indexers?days=3650").text
    check("History &middot; all time &middot; 3 grabs" in t, "All time counts every grab, also one from 500 days ago")
    check("History &middot; last 365 days &middot; 2 grabs" in cl.get("/indexers?days=365").text, "...while the last 365 days leave it out")
    cl.get("/indexers?days=3650")
    check(sel(cl.get("/redundancy").text) == "3650", "All time is remembered like the other windows")
    check("Grabs (all time)" in cl.get("/grabs?days=3650").text, "the Grabs page names the All time scope in words")
    check(main._cost_days(3650, "all", "all") in (500, 501), "pricing spreads the cost over the days since the first grab, not ten years")
    check(main._cost_days(90, "all", "all") == 90, "...and over the window itself otherwise")
    prefs.save_price("IdxA", 120, 12, False, None); settings.put("pricing_on", "1")
    t = cl.get("/indexers?days=3650").text
    check("since the first grab in view" in t, "the Cost help says what All time is spread over")
    settings.put("pricing_on", "0")

    # ---- Save as default and Reset (Indexers and Redundancy share them)
    cl.get("/indexers?days=90&source=all&instance=all")
    t = cl.get("/indexers").text
    check('class="view-acts"' not in t and 'id="view-save"' not in t, "on the default filters neither icon shows")
    t = cl.get("/indexers?days=30").text
    check('class="view-acts"' in t and 'form="view-save"' in t and 'id="view-save"' in t, "a changed filter shows Save as default and Reset")
    check('href="/indexers?days=90&amp;source=all&amp;instance=all"' in t, "Reset goes back to the default (90 days, all apps and clients)")
    check('data-tip="Save as default' in t and 'data-tip="Reset filters to the default' in t, "both icons have a tooltip")
    r = cl.post("/view/default", content=urlencode({"days": "30", "source": "radarr", "instance": "all", "back": "/indexers?days=30&source=radarr"}), headers=FORM)
    check(r.status_code == 303 and r.headers["location"] == "/indexers?days=30&source=radarr", "Save as default returns to the page it was on")
    check(settings.get(main.VIEW_DEFAULT) == "30|radarr|all", "...and stores the filters")
    t = cl.get("/indexers?days=30&source=radarr").text
    check('class="view-acts"' not in t, "the icons go away once the filters are the default")
    t = cl.get("/redundancy?days=7&source=radarr&drop=IdxA").text
    check('href="/redundancy?days=30&amp;source=radarr&amp;instance=all&amp;drop=IdxA"' in t, "Redundancy's Reset keeps the ticked indexers")
    other = TestClient(main.app, follow_redirects=False)        # another browser, same login, nothing remembered
    other.cookies.set("iw_session", cl.cookies.get("iw_session"))
    t = other.get("/indexers").text
    check(sel(t) == "30" and re.search(r'<option value="radarr"\s+selected', t), "a browser with nothing remembered opens on the saved default")
    r = cl.post("/view/default", content=urlencode({"days": "45", "source": "all", "instance": "all", "back": "https://evil.example/"}), headers=FORM)
    check(settings.get(main.VIEW_DEFAULT) == "30|radarr|all" and r.headers["location"] == "/indexers", "a window not on the menus is not saved, and only local pages are returned to")
    r = cl.post("/view/default", content=urlencode({"days": "3650", "source": "bogus", "instance": "", "back": "//evil.example/redundancy"}), headers=FORM)
    check(settings.get(main.VIEW_DEFAULT) == "3650|all|all" and r.headers["location"] == "/indexers", "an unknown app falls back to all; //host is not a local page")
    settings.put(main.VIEW_DEFAULT, "garbage")
    check(main.view_default() == {"days": 90, "source": "all", "instance": "all"}, "a broken stored default falls back to 90 days")

    # ---- Check still to run
    check(titles(cl.get("/grabs?checks=scheduled").text) == ["New Movie"], "Check still to run lists grabs with a check that has not run yet")
    check(">Check still to run</option>" in cl.get("/grabs").text, "...and is offered in the Checks filter")

    # ---- saved views
    t = cl.get("/grabs").text
    check('class="vmenu"' not in t, "with no saved views and no filters, the saved views icon stays out of the way")
    t = cl.get("/grabs?indexer=IdxA&page=2").text
    check('class="vmenu"' in t and 'name="query" value="indexer=IdxA"' in t, "with filters on, the menu offers to save them (without the page number)")
    r = cl.post("/grabs/views", content=urlencode({"name": "  Only   IdxA ", "query": "indexer=IdxA&page=3&evil=1&outcome=imported"}), headers=FORM)
    v = main.grab_views()
    check(r.status_code == 303 and v == [{"id": 1, "name": "Only IdxA", "q": "outcome=imported&indexer=IdxA"}], f"saving keeps the name (spaces tidied) and only the filters: {v}")
    check(r.headers["location"] == "/grabs?outcome=imported&indexer=IdxA", "...and shows the saved view")
    t = cl.get("/grabs?indexer=IdxA&outcome=imported").text
    check('href="/grabs?outcome=imported&amp;indexer=IdxA" aria-current="true">Only IdxA</a>' in t, "the view on screen is marked in the list")
    check('name="query"' not in t, "...and is not offered for saving again")
    cl.post("/grabs/views", content=urlencode({"name": "only idxa", "query": "indexer=IdxB"}), headers=FORM)
    v = main.grab_views()
    check(len(v) == 1 and v[0]["q"] == "indexer=IdxB" and v[0]["name"] == "only idxa", "saving under an existing name replaces that view")
    cl.post("/grabs/views", content=urlencode({"name": "Scheduled", "query": "checks=scheduled"}), headers=FORM)
    cl.post("/grabs/views", content=urlencode({"name": "", "query": "q=x"}), headers=FORM)
    check([x["name"] for x in main.grab_views()] == ["only idxa", "Scheduled"], "a view needs a name")
    r = cl.post("/grabs/views/2/rename", content=urlencode({"name": "Still to run", "back": "/grabs?checks=scheduled"}), headers=FORM)
    check(main.grab_views()[1]["name"] == "Still to run" and r.headers["location"] == "/grabs?checks=scheduled", "rename changes the name and returns to the same page")
    cl.post("/grabs/views/2/rename", content=urlencode({"name": "ONLY IDXA", "back": "/grabs"}), headers=FORM)
    check(main.grab_views()[1]["name"] == "Still to run", "a rename to a name already used is refused")
    r = cl.post("/grabs/views/1/delete", content=urlencode({"back": "https://evil.example/"}), headers=FORM)
    check([x["name"] for x in main.grab_views()] == ["Still to run"] and r.headers["location"] == "/grabs", "delete removes one view; only Grabs pages are returned to")
    cl.post("/grabs/views", content=urlencode({"name": "x" * 200, "query": "q=" + "y" * 500}), headers=FORM)
    v = main.grab_views()[-1]
    check(len(v["name"]) == main.VIEW_NAME_LEN and v["q"] == "q=" + "y" * 200, "long names and searches are cut to size")
    for i in range(40):
        cl.post("/grabs/views", content=urlencode({"name": f"v{i}", "query": f"q=v{i}"}), headers=FORM)
    check(len(main.grab_views()) == main.MAX_VIEWS, f"at most {main.MAX_VIEWS} views are kept")
    settings.put(main.GRAB_VIEWS, '[{"id": 1, "name": "<b>x</b>", "q": "q=\\"><script>"}, "junk", {"id": "2"}]')
    t = cl.get("/grabs").text
    check(main.grab_views() == [{"id": 1, "name": "<b>x</b>", "q": 'q="><script>'}] and "<b>x</b>" not in t and '"><script>' not in t,
          "stored views are checked and escaped when shown")
    settings.put(main.GRAB_VIEWS, "not json")
    check(main.grab_views() == [] and cl.get("/grabs").status_code == 200, "a broken stored list is treated as empty")

print(f"\n{sum(ok)}/{len(ok)} checks passed")
sys.exit(0 if all(ok) else 1)
