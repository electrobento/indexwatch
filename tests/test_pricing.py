"""Settings, Experimental, Pricing: off by default and invisible when off, cost per decisive grab, lifetime indexers (the
infinity mark, always kept on the Redundancy page), keeping the prices when switched off, and merges carrying them."""
import os, sys, tempfile
from datetime import timedelta
ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
sys.path.insert(0, ROOT)
os.environ["DATA_DIR"] = tempfile.mkdtemp()
ok = []
def check(c, msg):
    ok.append(bool(c)); print(("PASS " if c else "FAIL ") + msg)
from datetime import date
from urllib.parse import urlencode
from app import analysis, config as cfg, db, export, indexers, main, prefs, store
from fastapi.testclient import TestClient

FORM = {"content-type": "application/x-www-form-urlencoded"}
def post(cl, path, **kw): return cl.post(path, content=urlencode(kw), headers=FORM)
cfg.OFFSETS = [("24h", 86400)]
now = store.iso(store.now() - timedelta(days=2))
k = [0]
def grab(indexer, offers):
    """A grab whose final check saw `offers` {indexer: score}."""
    k[0] += 1
    gid = db.run("INSERT INTO grabs(source,instance,media_id,media_title,download_id,release_title,indexer,cf_score,grabbed_at,outcome,kind) "
                 "VALUES('radarr','radarr',?,?,?,?,?,100,?,'imported','single')", (k[0], f"Movie {k[0]}", f"d{k[0]}", f"Rel.{k[0]}", indexer, now)).lastrowid
    pid = db.run("INSERT INTO probes(grab_id,label,due_at,ran_at,status) VALUES(?, '24h',?,?, 'done')", (gid, now, now)).lastrowid
    for ix, sc in offers.items():
        db.run("INSERT INTO candidates(probe_id,guid,indexer,title,quality,quality_weight,cf_score,size,age_hours,rejections,is_pack) VALUES(?,?,?,?,?,?,?,?,?,?,0)",
               (pid, ix + str(k[0]), ix, f"Rel.{k[0]}", "WEBDL-1080p", 20, sc, 1, 1.0, "[]"))

# ---- the arithmetic
check(prefs.cost(None, 90, 3)["kind"] == "none", "no price: nothing to show")
c = prefs.cost({"paid": 30.0, "months": 12.0, "lifetime": 0, "ends": None}, 365.25, 10)
check(c["kind"] == "cost" and abs(c["window"] - 30) < 1e-9 and abs(c["per"] - 3) < 1e-9, "$30 for 12 months over a year with 10 decisive grabs is $3 each")
c = prefs.cost({"paid": 20.0, "months": 16.0, "lifetime": 0, "ends": None}, 90, 4)
check(abs(c["per"] - 20 / 16 * 90 / (365.25 / 12) / 4) < 1e-9, "any number of months works (16 months)")
check(prefs.cost({"paid": 20.0, "months": 12.0, "lifetime": 0, "ends": None}, 90, 0)["kind"] == "no_decisive", "no decisive grabs: no cost per grab")
check(prefs.cost({"paid": 200.0, "months": None, "lifetime": 1, "ends": None}, 90, 5)["kind"] == "lifetime", "lifetime: no cost per grab")
c = prefs.cost({"paid": 10.0, "months": 12.0, "lifetime": 0, "ends": "2027-01-10"}, 90, 1, today=date(2027, 1, 1))
check(c["days_left"] == 9 and c["ends"] == "2027-01-10", "the end date gives days left")

with TestClient(main.app, follow_redirects=False) as cl:
    post(cl, "/setup", password="longenough1", again="longenough1")
    db.run("INSERT OR REPLACE INTO instances(slot,app,name,url,api_key,enabled) VALUES('radarr','radarr','Movies','http://x','k',1)")
    main.CLIENTS["radarr"] = object()
    cfg.MIN_SAMPLE = 1
    for _ in range(4): grab("Paid", {"Paid": 500, "Life": 100, "Spare": 100})     # Paid decisive 4 times
    for _ in range(2): grab("Life", {"Life": 500, "Paid": 100})                  # Life decisive twice
    for _ in range(3): grab("Life", {"Life": 300, "Spare": 300})                 # Spare only ever ties with Life

    # ---- off by default: nothing about pricing anywhere
    check(prefs.pricing_on() is False, "pricing is off on a fresh install")
    page = cl.get("/").text
    check("Cost per decisive" not in page and "i-infinity\"/>" not in page.split("</svg>", 1)[-1], "off: no cost column and no lifetime mark on the Indexers page")
    red_before = analysis.redundancy(90)
    s = cl.get("/settings").text
    check('id="sec-pricing"' in s and 'data-tab="pricing">Pricing</a>' in s and 'name="paid_0"' in s, "0.8.1: Settings has its own Pricing section with a row per indexer")
    exp = s.split('id="sec-experimental"')[1].split("</section>")[0]
    check("paid_0" not in exp and "pricing_on" not in exp and "Check limits" in exp, "0.8.1: pricing is no longer under Experimental; check limits still are")

    # ---- entering prices (still off)
    rows = {r["name"]: r["i"] for r in main._ix_rows()}
    form = {f"name_{i}": n for n, i in rows.items()}
    bad = {**form, f"paid_{rows['Paid']}": "24", f"months_{rows['Paid']}": ""}
    r = post(cl, "/settings/pricing", **bad)
    check(r.status_code == 400 and "How many months" in r.text and 'data-start="pricing"' in r.text and prefs.get("Paid") is None,
          "a price without months is refused on the Experimental tab, nothing saved")
    check('value="24"' in r.text, "what was typed is kept after the error")
    r = post(cl, "/settings/pricing", **{**form, f"paid_{rows['Paid']}": "36,00", f"months_{rows['Paid']}": "18", f"ends_{rows['Paid']}": "2099-01-01",
                                          f"paid_{rows['Life']}": "150", f"months_{rows['Life']}": "12", f"life_{rows['Life']}": "1", "currency": "€"})
    check(r.status_code == 303 and r.headers["location"].endswith("#pricing"), "prices save and return to the Pricing tab")
    p = prefs.get("Paid"); l = prefs.get("Life")
    check(p["paid"] == 36.0 and p["months"] == 18.0 and p["ends"] == "2099-01-01" and not p["lifetime"], "total paid, months and end date are stored (36,00 read as 36.00)")
    check(l["lifetime"] == 1 and l["months"] is None, "lifetime is stored, without months")
    check(prefs.pricing_on() is False and "Cost per decisive" not in cl.get("/").text, "saving prices without ticking the box keeps pricing off and hidden")
    check(prefs.lifetime_names() == set() and analysis.redundancy(90, kept=prefs.lifetime_names())["order"] == red_before["order"], "off: Redundancy is exactly as before")

    r = post(cl, "/settings/pricing", **{**form, f"ends_{rows['Paid']}": "01/02/2099"})
    check(r.status_code == 400 and "YYYY-MM-DD" in r.text, "an end date in another format is refused")
    check('placeholder="YYYY-MM-DD"' in cl.get("/settings").text, "the end date box asks for YYYY-MM-DD")
    grab("Nodec", {"Nodec": 100, "Life": 100})
    prefs.save_price("Nodec", 5.0, 12.0, False, None)

    # ---- switched on
    post(cl, "/settings/pricing", **{**form, "pricing_on": "1", "currency": "€", f"paid_{rows['Paid']}": "36", f"months_{rows['Paid']}": "18",
                                     f"ends_{rows['Paid']}": "2099-01-01", f"life_{rows['Life']}": "1", f"paid_{rows['Life']}": "150"})
    check(prefs.pricing_on(), "ticking the box turns pricing on")
    page = cl.get("/?days=90").text
    per = 36 / 18 * 90 / (365.25 / 12) / 4
    check("Cost per decisive" in page and f"€{per:,.2f}" in page, f"the cost column shows total paid scaled to the window, over decisive grabs (€{per:.2f})")
    check("Lifetime subscription" in page and "#i-infinity" in page, "a lifetime indexer gets the infinity mark with a tooltip")
    check('Cost per decisive</span><span class="lifetime" title="Lifetime"' in page and "Cost per decisive</span>Lifetime" not in page, "its cost column shows the infinity mark with a Lifetime tooltip")
    check('Cost per decisive</span>–</td>' in page, "an indexer without a price shows a dash")
    check("no decisive" not in page and page.count('Cost per decisive</span>–</td>') >= 2, "no decisive grabs also shows a dash")
    check(page.count('class="pill keep"') >= 1 and "Lifetime</span></span>" not in page, "the verdict column is unchanged")

    # ---- Redundancy: lifetime always kept, still covers
    r = analysis.redundancy(90, kept=prefs.lifetime_names())
    check(r["kept_always"] == ["Life"] and all(s["indexer"] != "Life" for s in r["order"]), "a lifetime indexer is never in the drop order")
    check("Spare" in r["safe"] and "Life" not in r["safe"], "it still covers grabs: Spare (only ever tied with Life) is safe to drop")
    r = analysis.redundancy(90, drop=["Life", "Spare"], kept=prefs.lifetime_names())
    check(r["custom"]["dropped"] == ["Spare"] and "Life" in r["custom"]["kept"], "a lifetime indexer cannot be ticked for dropping")
    page = cl.get("/redundancy?days=90").text
    check('value="Life"' not in page and "always kept" in page.lower(), "the Redundancy picker shows it as always kept, not as a choice")
    j = cl.get("/api/redundancy.json?days=90&drop=Life").json()
    check(j["custom"] is None and j["kept_always"] == ["Life"], "the JSON follows the same rule")

    # ---- exports are unchanged
    files = export.build_all(days=90)
    check("cost" not in files["indexers.csv"].splitlines()[0].lower() and "lifetime" not in files["indexers.csv"].lower(), "exports carry no pricing")

    # ---- turning it off keeps the data
    post(cl, "/settings/pricing", **{**form, f"paid_{rows['Paid']}": "36", f"months_{rows['Paid']}": "18", f"ends_{rows['Paid']}": "2099-01-01",
                                     f"life_{rows['Life']}": "1", f"paid_{rows['Life']}": "150"})
    check(not prefs.pricing_on() and "Cost per decisive" not in cl.get("/").text and prefs.get("Paid")["paid"] == 36.0, "off again: hidden, prices kept")
    check(analysis.redundancy(90, kept=prefs.lifetime_names())["kept_always"] == [], "off again: Redundancy treats lifetime indexers like any other")
    settings_page = cl.get("/settings").text
    check('value="36"' in settings_page and 'value="2099-01-01"' in settings_page, "the Settings page still shows what was entered")

    # ---- merge carries the price to the surviving name
    db.run("INSERT INTO grabs(source,instance,media_id,media_title,indexer,grabbed_at) VALUES('radarr','radarr',500,'x','Paid (old)',?)", (now,))
    prefs.save_price("Paid (old)", 99.0, 12.0, False, None); prefs.save_limit("Paid (old)", 40)
    indexers.merge("Paid (old)", "Paid")
    check(prefs.get("Paid")["paid"] == 36.0 and prefs.get("Paid")["daily_limit"] == 40 and prefs.get("Paid (old)") is None,
          "the surviving name keeps its own price, takes the limit it lacked, and the old name's row is gone")
    db.run("INSERT INTO grabs(source,instance,media_id,media_title,indexer,grabbed_at) VALUES('radarr','radarr',501,'x','Renamed',?)", (now,))
    db.run("INSERT INTO grabs(source,instance,media_id,media_title,indexer,grabbed_at) VALUES('radarr','radarr',502,'x','Brand new name',?)", (now,))
    prefs.save_price("Renamed", 12.0, 6.0, False, "2030-01-01")
    indexers.merge("Renamed", "Brand new name")
    check(prefs.get("Brand new name")["paid"] == 12.0 and prefs.get("Brand new name")["ends"] == "2030-01-01", "a name with no price takes the merged name's price")

print(f"{sum(ok)}/{len(ok)} checks passed")
sys.exit(0 if all(ok) else 1)
