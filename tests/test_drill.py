"""Indexers page: every count is a link to exactly the grabs behind it."""
import os, sys, tempfile, re
ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
sys.path.insert(0, ROOT)
os.environ.update({"DATA_DIR": tempfile.mkdtemp()})
ok = []
def check(c, msg):
    ok.append(bool(c)); print(("PASS " if c else "FAIL ") + msg)
from urllib.parse import urlencode, quote, parse_qs, urlsplit
from app import analysis, db, demo, main, worker
worker.start = lambda clients: None      # no background syncing in this test
from fastapi.testclient import TestClient

FORM = {"content-type": "application/x-www-form-urlencoded"}
db.init(); demo.seed()          # sample data, used here as an ordinary database
db.run("UPDATE instances SET enabled=0")   # keep the app from trying to sync the made-up instances
def total(html):
    m = re.search(r"of (\d+) grabs?", html)
    return int(m.group(1)) if m else (0 if "No grabs match" in html else None)

with TestClient(main.app, follow_redirects=False) as cl:
    cl.post("/setup", content=urlencode({"password": "longenough1", "again": "longenough1"}), headers=FORM)
    main.CLIENTS["radarr"] = object()    # the dashboard only draws its table when an instance is connected
    for scope in ({"days": 90}, {"days": 90, "source": "sonarr"}, {"days": 30, "source": "all", "instance": "Sonarr (TV)"}):
        rep = analysis.build_report(scope["days"], scope.get("source", "all"), scope.get("instance", "all"))
        page = cl.get("/?" + urlencode({k: v for k, v in scope.items()})).text
        bad, n_checked, n_links = [], 0, 0
        for r in rep["indexers"]:
            for col, key in (("decisive_early", "decisive_early"), ("decisive_final", "decisive_final"), ("top_final", "top_final"), ("seen_final", "seen_final")):
                q = {"days": scope["days"], "credit": col, "by": r["indexer"]}
                if scope.get("source", "all") != "all": q["source"] = scope["source"]
                if scope.get("instance", "all") != "all": q["client"] = scope["instance"]
                if r[key]:
                    n_links += any(parse_qs(urlsplit(h.replace("&amp;", "&")).query) == {k: [str(v)] for k, v in q.items()}
                                   for h in re.findall(r'<a class="cnt" href="([^"]+)"', page))
                got = total(cl.get("/grabs?" + urlencode(q)).text)
                n_checked += 1
                if got != r[key] and not (r[key] == 0 and got in (0, None)):
                    bad.append((r["indexer"], col, r[key], got))
            for key, extra in (("grabs", {}), ("imported", {"outcome": "imported"}), ("failed", {"outcome": "failed"})):
                q = {"days": scope["days"], "indexer": r["indexer"], **extra}
                if scope.get("source", "all") != "all": q["source"] = scope["source"]
                if scope.get("instance", "all") != "all": q["client"] = scope["instance"]
                got = total(cl.get("/grabs?" + urlencode(q)).text)
                n_checked += 1
                if got != r[key] and not (r[key] == 0 and got in (0, None)):
                    bad.append((r["indexer"], key, r[key], got))
        check(not bad, f"{scope}: all {n_checked} counts equal the number of grabs their link lists {bad[:3]}")
        check(n_links > 10, f"{scope}: the numbers on the page are links ({n_links})")

    ix = analysis.build_report(90)["indexers"][0]["indexer"]
    q = urlencode({"days": 90, "credit": "decisive_final", "by": ix})
    r = cl.get("/grabs?" + q); t = r.text
    check("only indexer offering the top-ranked release at the 24h check" in t and ix in t and "last 90 days" in t and "Show all grabs" in t, "the page says which grabs these are and for which window")
    check(re.search(r'<input type="hidden" name="credit" value="decisive_final">', t) and f'name="by" value="{ix}"' in t, "searching inside the list keeps the scope")
    check("credit=decisive_final" in re.search(r'class="sortlink[^"]*" href="([^"]+)"', t).group(1), "sorting keeps the scope")
    only_ids = set(re.findall(r'href="/grabs/(\d+)"', t))
    want = {str(i) for i in analysis.credited_ids(90, "all", "all", "decisive_final", ix)}
    check(only_ids <= want and (len(want) > 50 or only_ids == want), "the listed grabs are exactly the credited ones")
    t2 = cl.get("/grabs?" + q + "&q=zzzznothing").text
    check(total(t2) in (0, None), "search narrows within the scope")
    check("Show all grabs" not in cl.get("/grabs").text, "no banner on the plain Grabs page")
    check(total(cl.get("/grabs?credit=decisive_final").text) == total(cl.get("/grabs").text) and "Show all grabs" not in cl.get("/grabs?credit=decisive_final").text, "a credit without an indexer is ignored")
    check(cl.get("/grabs?credit=bogus&by=x&days=abc&source=zzz").status_code == 200 and "Show all grabs" not in cl.get("/grabs?credit=bogus&by=x&days=abc&source=zzz").text, "nonsense parameters are ignored, not errors")
    check(cl.get("/grabs?credit=decisive_final&by=Nobody").status_code == 200 and total(cl.get("/grabs?credit=decisive_final&by=Nobody").text) in (0, None), "an unknown indexer lists nothing")
    inj = cl.get("/grabs?" + urlencode({"credit": "top_final", "by": "<script>alert(1)</script>"})).text
    check("<script>alert(1)</script>" not in inj, "the indexer name is escaped on the page")
    check(total(cl.get("/grabs?days=7").text) < total(cl.get("/grabs?days=90").text) <= total(cl.get("/grabs").text), "a window alone limits the list")

print(f"{sum(ok)}/{len(ok)} checks passed"); sys.exit(0 if all(ok) else 1)
