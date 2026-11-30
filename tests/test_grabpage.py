"""Grab page: "Top" only on releases that count; excluded releases say why."""
import json, os, re, sys, tempfile
ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
sys.path.insert(0, ROOT)
os.environ["DATA_DIR"] = tempfile.mkdtemp()
ok = []
def check(c, msg):
    ok.append(bool(c)); print(("PASS " if c else "FAIL ") + msg)
from urllib.parse import urlencode
from app import analysis, config as cfg, db, main, store
from fastapi.testclient import TestClient

FORM = {"content-type": "application/x-www-form-urlencoded"}
now = store.iso(store.now())
BIG = "755.2 MB is larger than maximum allowed 640.0 MB (for 20min)"; CUT = "Existing file meets cutoff: SDTV"

with TestClient(main.app, follow_redirects=False) as cl:
    cl.post("/setup", content=urlencode({"password": "longenough1", "again": "longenough1"}), headers=FORM)
    db.run("INSERT OR REPLACE INTO instances(slot,app,name,url,api_key,enabled) VALUES('sonarr','sonarr','TV','http://x','k',1)")
    gid = db.run("INSERT INTO grabs(source,instance,media_id,media_title,download_id,release_title,indexer,cf_score,grabbed_at,outcome,kind) VALUES('sonarr','sonarr',1,'Show S06E11','d1','x','Slug',1,?, 'imported','single')", (now,)).lastrowid
    pid = db.run("INSERT INTO probes(grab_id,label,due_at,ran_at,status) VALUES(?, '24h',?,?, 'done')", (gid, now, now)).lastrowid
    def cand(ix, title, q, qw, cf, rej, pack=0):
        db.run("INSERT INTO candidates(probe_id,guid,indexer,title,quality,quality_weight,cf_score,size,age_hours,rejections,is_pack) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
               (pid, ix + title, ix, title, q, qw, cf, 1, 1.0, json.dumps(rej), pack))
    cand("Slug", "Rel.WEBDL.a", "WEBDL-720p", 1201, 1, [CUT])
    cand("Slug", "Rel.WEBRip.big", "WEBRip-720p", 1101, 1, [BIG, CUT])
    cand("Slug", "Rel.WEBDL.b", "WEBDL-720p", 1201, 1, [CUT])
    cand("Other", "Rel.HDTV", "HDTV-720p", 1001, 0, [CUT])
    cand("Other", "Rel.Bad.Lang", "WEBDL-720p", 1201, 1, ["Wrong language"])
    cand("Third", "Rel.Blocked", "WEBDL-720p", 1201, 1, ["Blocklisted: group"])
    cand("Third", "Rel.Pack", "WEBDL-720p", 1201, 1, [], pack=1)
    t = cl.get(f"/grabs/{gid}").text
    trs = {re.search(r"<td class=\"wrap\"><span class=\"lbl\">Release</span>([^<]+)", tr).group(1): tr
           for tr in re.findall(r'<tr class="[^"]*">.*?</tr>', t, re.S)}
    top = {k: "is-top" in v.split(">")[0] for k, v in trs.items()}
    check(top["Rel.WEBDL.a"] and top["Rel.WEBDL.b"], "both eligible best releases of the top indexer are marked Top")
    check(not top["Rel.WEBRip.big"], "the oversize release with the same score is NOT marked Top")
    check(not top["Rel.HDTV"] and not top["Rel.Bad.Lang"] and not top["Rel.Blocked"] and not top["Rel.Pack"], "other releases are not Top")
    check(t.count('<span class="tag pri">Top</span>') == 2, "exactly two Top badges on the page")
    nc = lambda k: re.search(r"Not counted: ([^<]+)<", trs[k])
    check(nc("Rel.WEBRip.big") and nc("Rel.WEBRip.big").group(1) == "size limit", "oversize: Not counted: size limit")
    check(nc("Rel.Bad.Lang").group(1) == "language" and nc("Rel.Blocked").group(1) == "blocklisted" and nc("Rel.Pack").group(1) == "pack", "language, blocklisted and pack reasons")
    check(not nc("Rel.WEBDL.a") and not nc("Rel.HDTV"), "releases that count carry no Not counted tag, even with a library-state rejection")
    check("dim" in trs["Rel.WEBRip.big"].split(">")[0] and "dim" not in trs["Rel.WEBDL.a"].split(">")[0], "excluded rows are still dimmed")
    a = analysis.build_report(90, "all", "all")
    by = {r["indexer"]: r for r in a["indexers"]}
    check(by["Slug"]["decisive_final"] == 1, "the verdict itself was already right: Slug is decisive from its eligible releases")
    check(analysis.excluded_reason([CUT, "Existing file on disk has a equal or higher Custom Format score: 1650"], 0, cfg.IGNORABLE) is None
          and analysis.excluded_reason(["Release in queue already", "Custom Format score 3 is below minimum 10"], 0, cfg.IGNORABLE) == "custom format score"
          and analysis.excluded_reason(["Something odd"], 0, cfg.IGNORABLE) == "rejected by Radarr/Sonarr", "reason labels")
print(f"{sum(ok)}/{len(ok)} checks passed"); sys.exit(0 if all(ok) else 1)
