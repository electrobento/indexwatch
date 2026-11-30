import json, sys, os
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from app.analysis import analyze

def c(ix, cf, qw=20, rej=()):
    return {"indexer": ix, "cf_score": cf, "quality_weight": qw, "title": "t", "quality": "q", "rejections": json.dumps(list(rej))}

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
print("analysis tests passed")

a = analyze([{**c("A", 3000)}, {**c("C", 9000), "is_pack": 1}], IG)          # pack excluded from comparison
assert a["top"] == ["A"] and a["sole_source"]
assert analyze([{**c("C", 9000), "is_pack": 1}], IG) is None
print("pack tests passed")
