"""Grabs page: search, filters, sorting, pages; Indexers page layout changes."""
import os, sys, tempfile, re
ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
sys.path.insert(0, ROOT)
os.environ.update({"DATA_DIR": tempfile.mkdtemp()})
ok = []
def check(c, msg):
    ok.append(bool(c)); print(("PASS " if c else "FAIL ") + msg)
from datetime import datetime, timedelta, timezone
from urllib.parse import urlencode
from app import db, main, settings, store
from fastapi.testclient import TestClient

FORM = {"content-type": "application/x-www-form-urlencoded"}
def titles(html): return re.findall(r'<td class="title"><a href="/grabs/\d+">(.*?)</a>', html)

with TestClient(main.app, follow_redirects=False) as cl:
    cl.post("/setup", content=urlencode({"password": "longenough1", "again": "longenough1"}), headers=FORM)
    settings.save({"tz": "America/Denver"})
    base = datetime(2026, 11, 1, 12, 0, tzinfo=timezone.utc)
    db.run("INSERT OR REPLACE INTO instances(slot,app,name,url,api_key,enabled) VALUES('radarr','radarr','Movies','http://x','k',1)") if False else None
    n = 0
    def add(title, idx, outcome, score, days, inst="radarr", rel=None):
        global n; n += 1
        cur = db.run("INSERT INTO grabs(source,instance,media_id,media_title,download_id,release_title,indexer,cf_score,grabbed_at,outcome) VALUES(?,?,?,?,?,?,?,?,?,?)",
                     ("radarr" if inst.startswith("radarr") else "sonarr", inst, n, title, f"d{n}", rel or f"{title}.2160p", idx, score, store.iso(base + timedelta(days=days)), outcome))
        db.run("INSERT INTO probes(grab_id,label,due_at,status) VALUES(?,?,?, 'done')", (cur.lastrowid, "24h", store.iso(base)))
    add("Alpha Movie", "IdxA", "imported", 100, 1)
    add("Beta Movie", "IdxB", "failed", 50, 2)
    add("Gamma Show S01E01", "IdxA", "pending", None, 3, "sonarr")
    add("Delta 100% Real_Deal", "IdxC", "imported", 200, 4, rel="Delta.100%.Real_Deal.REPACK")
    add("Epsilon", "IdxB", "ignored", 0, 5)
    r = cl.get("/grabs"); t = titles(r.text)
    check(r.status_code == 200 and t == ["Epsilon", "Delta 100% Real_Deal", "Gamma Show S01E01", "Beta Movie", "Alpha Movie"], f"default: newest first, all grabs shown: {t}")
    check("Showing 1&ndash;5 of 5 grabs" in r.text, "summary line shows the range and the total")
    check(titles(cl.get("/grabs?q=movie").text) == ["Beta Movie", "Alpha Movie"], "search matches the title, case-insensitively")
    check(titles(cl.get("/grabs?q=repack").text) == ["Delta 100% Real_Deal"], "search matches the release name")
    check(titles(cl.get("/grabs?q=idxc").text) == ["Delta 100% Real_Deal"], "search matches the indexer")
    check(titles(cl.get("/grabs?q=movie+idxb").text) == ["Beta Movie"], "several words: every word must match")
    check(titles(cl.get("/grabs?q=%25").text) == ["Delta 100% Real_Deal"] and titles(cl.get("/grabs?q=_").text) == ["Delta 100% Real_Deal"], "% and _ are searched literally, not as wildcards")
    check(titles(cl.get("/grabs?q=%27%3B+DROP+TABLE+grabs%3B--").text) == [] and db.row("SELECT COUNT(*) n FROM grabs")["n"] == 5, "SQL in the search box is just text")
    check(titles(cl.get("/grabs?outcome=failed").text) == ["Beta Movie"], "outcome filter")
    check(titles(cl.get("/grabs?outcome=bogus").text) and len(titles(cl.get("/grabs?outcome=bogus").text)) == 5, "unknown outcome is ignored")
    check(titles(cl.get("/grabs?indexer=IdxA").text) == ["Gamma Show S01E01", "Alpha Movie"], "indexer filter")
    check(titles(cl.get("/grabs?instance=sonarr").text) == ["Gamma Show S01E01"], "instance filter")
    check(titles(cl.get("/grabs?from=2026-11-04&to=2026-11-05").text) == ["Delta 100% Real_Deal", "Gamma Show S01E01"], "date range is inclusive of both days")
    check(titles(cl.get("/grabs?from=2026-11-07").text) == [] and "No grabs match these filters" in cl.get("/grabs?from=2026-11-07").text, "no matches: says so and offers to clear the filters")
    check(len(titles(cl.get("/grabs?from=garbage&to=2026-99-99").text)) == 5, "bad dates are ignored")
    # day boundaries use the display timezone (Denver is UTC-7 in November)
    db.run("INSERT INTO grabs(source,instance,media_id,media_title,download_id,release_title,indexer,grabbed_at,outcome) VALUES('radarr','radarr',99,'Late Night','z','Late.Night','IdxA','2026-11-10T05:30:00Z','imported')")
    check("Late Night" in titles(cl.get("/grabs?from=2026-11-09&to=2026-11-09").text) and "Late Night" not in titles(cl.get("/grabs?from=2026-11-10&to=2026-11-10").text),
          "05:30 UTC on the 10th is still the 9th in Denver, so the date filter uses your timezone")
    db.run("DELETE FROM grabs WHERE media_id=99")
    check(titles(cl.get("/grabs?sort=title&dir=asc").text)[:2] == ["Alpha Movie", "Beta Movie"], "sort by title A-Z")
    check(titles(cl.get("/grabs?sort=score&dir=desc").text)[:2] == ["Delta 100% Real_Deal", "Alpha Movie"], "sort by score, highest first")
    check(titles(cl.get("/grabs?sort=when&dir=asc").text)[0] == "Alpha Movie", "sort by when, oldest first")
    check(len(titles(cl.get("/grabs?sort=password;drop&dir=sideways").text)) == 5, "unknown sort values fall back safely")
    p = cl.get("/grabs?sort=title&dir=asc").text
    check('aria-sort="ascending"' in p and 'aria-sort="descending"' not in p and 'href="/grabs?sort=title"' in p and 'href="/grabs?sort=indexer&amp;dir=asc"' in p, "clicking the sorted column flips its order; the sorted column is marked")
    # collapsible filters: search stays visible, the rest folds away
    pg0 = cl.get("/grabs").text
    check('id="g-q"' in pg0 and '<details class="gfold">' in pg0 and pg0.index('id="g-q"') < pg0.index('<details class="gfold"'), "search box is at the top; the filters sit in a closed Filters section")
    pg1 = cl.get("/grabs?outcome=failed&indexer=IdxB").text
    check('<details class="gfold" open>' in pg1 and '<span class="count">2</span>' in pg1, "with filters active the section opens and shows how many")
    pg2 = cl.get("/grabs?q=movie").text
    check('<details class="gfold">' in pg2 and 'class="count"' not in pg2, "a search alone does not open the section or count as a filter")
    # pages
    for i in range(120): add(f"Bulk {i:03d}", "IdxZ", "imported", i, -10 - i / 100)
    r = cl.get("/grabs"); check(len(titles(r.text)) == 50 and "Page 1 of 3" in r.text and 'rel="next"' in r.text and "Showing 1&ndash;50 of 125" in r.text, "50 per page by default, with page controls")
    r2 = cl.get("/grabs?page=3"); check(len(titles(r2.text)) == 25 and "Page 3 of 3" in r2.text and 'rel="prev"' in r2.text and "Showing 101&ndash;125 of 125" in r2.text, "last page holds the remainder")
    check(titles(cl.get("/grabs?page=3").text) != titles(cl.get("/grabs?page=2").text) and not set(titles(r.text)) & set(titles(cl.get("/grabs?page=2").text)), "pages do not overlap")
    check("Page 3 of 3" in cl.get("/grabs?page=999").text and "Page 1 of 3" in cl.get("/grabs?page=-4").text and "Page 1 of 3" in cl.get("/grabs?page=x").text, "out-of-range or junk page numbers are clamped")
    check(len(titles(cl.get("/grabs?per=250").text)) == 125 and "Page" not in cl.get("/grabs?per=250").text.split('<table')[1], "250 per page shows all 125 and no pager")
    check(len(titles(cl.get("/grabs?per=7").text)) == 50, "only 50, 100 and 250 are accepted as page sizes")
    r = cl.get("/grabs?q=bulk&sort=score&dir=asc&page=2&per=50")
    check('href="/grabs?q=bulk&amp;sort=score&amp;dir=asc&amp;page=3"' in r.text, "page links keep the search, sort and page size")
    check(titles(cl.get("/grabs?q=bulk&per=100&page=2").text)[0:1] != [] and len(titles(cl.get("/grabs?q=bulk&per=100&page=2").text)) == 20, "search + paging together")
    # checks shown for every row (fetched in one go)
    check(cl.get("/grabs?per=250").text.count("24h: done") == 125, "every row still shows its checks")
    # the escaped search text is shown back safely
    check("<script>x" not in cl.get("/grabs?q=%3Cscript%3Ex").text, "search text is escaped when shown back")
    # ---- other pages
    r = cl.get("/")
    check('href="/redundancy?' not in r.text.split("</nav>")[1].split("<table")[0] and "Export data (CSV)" not in r.text, "Indexers page no longer has the Joint redundancy / Export buttons")
    r = cl.get("/instances"); check("Address Radarr and Sonarr use to reach IndexWatch" not in r.text, "Instances page: address box gone")
print(f"\n{sum(ok)}/{len(ok)} checks passed"); sys.exit(0 if all(ok) else 1)
