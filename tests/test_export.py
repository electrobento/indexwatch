"""Export must never contain what was downloaded. Plants distinctive strings in every field that could leak."""
import json, os, sys, tempfile, zipfile, io
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
os.environ["DATA_DIR"] = tempfile.mkdtemp()
os.environ["TZ"] = "America/Denver"
from app import config as cfg, db, export, store, analysis
db.init()

SECRETS = ["ZEBRA.QUOKKA.MOVIE", "Zebra Quokka", "SECRETGUID99", "DLID-777", "GroupXyzzy", "9988776"]
now = store.iso(store.now())
db.run("INSERT INTO grabs(source,instance,media_id,media_title,download_id,release_title,indexer,size,quality,cf_score,"
       "grabbed_at,outcome,outcome_at,kind) VALUES('radarr','clientA',9988776,'Zebra Quokka (2026)','DLID-777',"
       "'Zebra.Quokka.MOVIE.2026.2160p-GroupXyzzy','IdxA',18000000000,'WEBDL-2160p',6200,?, 'imported',?, 'single')", (now, now))
for label in ("5m", "24h"):
    db.run("INSERT INTO probes(grab_id,label,due_at,ran_at,status) VALUES(1,?,?,?, 'done')", (label, now, now))
pid = {r["label"]: r["id"] for r in db.rows("SELECT id,label FROM probes")}
def cand(label, ix, title, cf, rej):
    db.run("INSERT INTO candidates(probe_id,guid,indexer,title,quality,quality_weight,cf_score,size,age_hours,rejections,is_pack)"
           " VALUES(?,?,?,?,?,?,?,?,?,?,0)", (pid[label], "https://x/SECRETGUID99/" + title, ix, title, "WEBDL-2160p", 20, cf,
                                              18000000000, 2.0, json.dumps(rej)))
T = "Zebra.Quokka.MOVIE.2026.2160p-GroupXyzzy"
for label in ("5m", "24h"):
    cand(label, "IdxA", T, 6200, ["Release in queue already. Zebra Quokka"])
    cand(label, "IdxB", T, 6200, [])
    cand(label, "IdxC", "Other.Release.2160p", 4000, ["Blocklisted: Zebra Quokka"])

files = export.build_all(90, "all", "all")
blob = "\n".join(files.values()) + export.build_zip(files).decode("latin1")
for s in SECRETS:
    assert s not in "\n".join(files.values()), f"LEAK: {s}"
    zb = zipfile.ZipFile(io.BytesIO(export.build_zip(files)))
    assert all(s not in zb.read(n).decode() for n in zb.namelist()), f"LEAK in zip: {s}"

import csv
cands = list(csv.DictReader(io.StringIO(files["candidates.csv"])))
a = [c for c in cands if c["check"] == "24h" and c["indexer"] == "IdxA"][0]
b = [c for c in cands if c["check"] == "24h" and c["indexer"] == "IdxB"][0]
c_ = [c for c in cands if c["check"] == "24h" and c["indexer"] == "IdxC"][0]
assert a["release_key"] == b["release_key"] != "" and a["release_key"] != c_["release_key"]   # same release, linked
assert a["is_grabbed_release"] == "1" and b["is_grabbed_release"] == "1" and c_["is_grabbed_release"] == "0"
assert a["rejection_classes"] == "library_state" and a["eligible"] == "1"                       # state-only -> still eligible
assert c_["rejection_classes"] == "blocklisted" and c_["eligible"] == "0"
assert set(cands[0].keys()) == set(export.CAND_COLS)
grabs = list(csv.DictReader(io.StringIO(files["grabs.csv"])))
assert len(grabs) == 1 and grabs[0]["grab_id"] == "1" and grabs[0]["final_decisive"] == "0"      # A and B tie
assert grabs[0]["final_top_indexers"] in ("IdxA|IdxB", "IdxB|IdxA") and grabs[0]["final_grabbed_indexer_was_top"] == "1"
assert grabs[0]["size_gib"] == "16.8"
assert "media_id" not in files["grabs.csv"] and "download_id" not in files["grabs.csv"] and "title" not in files["grabs.csv"].split("\n")[0]
inds = list(csv.DictReader(io.StringIO(files["indexers.csv"])))
by = {i["indexer"]: i for i in inds}
assert set(by) == {"IdxA", "IdxB"}   # IdxB only seen in re-checks; IdxC is blocklisted so not eligible
assert by["IdxA"]["grabs"] == "1" and by["IdxB"]["grabs"] == "0" and by["IdxA"]["verdict"] == "Not enough data"
assert by["IdxA"]["decisive_final"] == "0" and by["IdxA"]["top_ranked_final"] == "1"

# formula injection guard
assert export.to_csv(["x"], [["=1+1"], ["-5"], [-5]]).split("\n")[1:4] == ["'=1+1", "'-5", "-5"]
# rejection classes
rc = export.rejection_classes
assert rc(["Existing file on disk has a equal or higher Custom Format score"]) == "library_state"
assert rc(["Quality for release is not wanted", "Wrong language in release"]) == "language|quality"
assert rc(["Something weird mentioning The Movie Name"]) == "other"
assert rc(["Message about nothing"]) == "other"      # 'message' must not match the age rule

# timezone: Nov = MST (UTC-7), Jul = MDT (UTC-6)
assert store.local("2026-11-26T18:00:00Z") == "2026-11-26 11:00"
assert store.local("2026-07-01T18:00:00Z") == "2026-07-01 12:00"
assert store.local(None) == ""
print("export + timezone tests passed")
