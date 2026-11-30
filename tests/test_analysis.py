import json, sys, os
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from app.analysis import analyze

def c(ix, cf, qw=20, rej=(), q=None):
    return {"indexer": ix, "cf_score": cf, "quality_weight": qw, "title": "t", "quality": q or f"Q{qw}", "rejections": json.dumps(list(rej))}

IG = ["in queue", "existing file"]
a = analyze([c("A", 6200), c("B", 4500), c("C", 4000)], IG)
assert a["decisive"] and a["top"] == ["A"] and a["gap_cf"] == 1700
a = analyze([c("A", 6200), c("B", 6200)], IG)
assert not a["decisive"] and set(a["top"]) == {"A", "B"}
a = analyze([c("A", 6200), c("B", 9000, rej=["Blocklisted"])], IG)          # ineligible ignored
assert a["top"] == ["A"] and a["sole_source"]
a = analyze([c("A", 6200, rej=["Release in queue already"]), c("B", 100)], IG)  # state-only rejection still counts
assert a["top"] == ["A"]
a = analyze([c("A", 100, qw=30), c("B", 9000, qw=20)], IG)                   # quality tier beats score
assert a["top"] == ["A"] and a["quality_gap"] and a["gap_cf"] is None
assert analyze([c("A", 1, rej=["Blocklisted"])], IG) is None

# PROPER/REPACK: Radarr/Sonarr add +1 to the weight (1301 -> 1302). Same quality name = same tier, so score decides.
a = analyze([c("Ninja", 5, qw=1302, q="Bluray-1080p Remux"), c("Slug", 1650, qw=1301, q="Bluray-1080p Remux")], IG)
assert a["top"] == ["Slug"] and a["decisive"] and a["gap_cf"] == 1645 and not a["quality_gap"] and a["next_quality"] is None
a = analyze([c("A", 35, qw=1502, q="WEBDL-2160p"), c("B", 35, qw=1501, q="WEBDL-2160p")], IG)   # repack of an identical release: tie
assert not a["decisive"] and set(a["top"]) == {"A", "B"}
a = analyze([c("A", 10, qw=1502, q="WEBDL-2160p"), c("B", 10, qw=1502, q="WEBDL-2160p"), c("C", 900, qw=1501, q="WEBDL-2160p")], IG)
assert a["top"] == ["C"] and a["gap_cf"] == 890
a = analyze([c("A", 100, qw=1302, q="Bluray-1080p Remux"), c("B", 9000, qw=1001, q="WEBDL-1080p")], IG)   # real tier gap still wins
assert a["top"] == ["A"] and a["quality_gap"] and a["next_quality"] == "WEBDL-1080p"
assert a["gap_cf"] is None
a = analyze([{**c("A", 5, qw=1302), "quality": None}, {**c("B", 9, qw=1301), "quality": None}], IG)   # no quality name: raw weight
assert a["top"] == ["A"] and a["quality_gap"]
print("analysis tests passed")

a = analyze([{**c("A", 3000)}, {**c("C", 9000), "is_pack": 1}], IG)          # pack excluded from comparison
assert a["top"] == ["A"] and a["sole_source"]
assert analyze([{**c("C", 9000), "is_pack": 1}], IG) is None
print("pack tests passed")
