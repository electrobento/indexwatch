import os, sys
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from app.analysis import cost_of_dropping as cost, drop_order, explain_drop

r1, r0 = (20, 6200), (20, 4000)
checks = ([{"A": r1, "B": r1, "C": r0}] * 6      # A and B always tie at the top
          + [{"C": r1}] * 2                      # only C has it
          + [{"A": r1, "B": r0, "D": r0}] * 2    # A alone on top, B and D lower
          + [{"D": r1}])                         # only D has it

assert cost(checks, {"B"})["affected"] == 0                                    # B is fully covered by A
c = cost(checks, {"A"}); assert c["affected"] == 2 and c["avg_pts"] == 2200 and c["lost"] == 0
c = cost(checks, {"A", "B"})                                                   # each alone is free-ish, together they hurt
assert c["affected"] == 8 and c["lost"] == 0 and c["qdrop"] == 0 and c["avg_pts"] == 2200
c = cost(checks, {"A", "B", "C", "D"}); assert c["affected"] == 11 and c["lost"] == 11
assert cost(checks, set())["affected"] == 0

steps = drop_order(checks, ["A", "B", "C", "D"])
assert [s["indexer"] for s in steps] == ["B", "D", "C"], [s["indexer"] for s in steps]
assert [s["affected"] for s in steps] == [0, 1, 3] and [s["kept"] for s in steps] == [3, 2, 1]
assert [s["added"] for s in steps] == [0, 1, 2]
assert all(a["affected"] <= b["affected"] for a, b in zip(steps, steps[1:]))   # cost never goes down as you drop more

q = cost([{"A": (30, 100), "B": (20, 9000)}], {"A"})                           # quality tier beats score
assert q["affected"] == 1 and q["qdrop"] == 1 and q["avg_pts"] is None
assert drop_order([], []) == [] and drop_order([{"A": r1}], ["A"]) == []       # nothing to drop with one indexer
# explain_drop: who held the lost releases, and ties among the dropped set
e = explain_drop(checks, {"A", "B"})
assert e["holders"] == {"A": 8, "B": 6} and e["tied"] == 6, e                 # 6 grabs tied A/B; 2 had A alone on top
e = explain_drop(checks, {"B"}); assert e["holders"] == {} and e["tied"] == 0   # B alone is fully covered
e = explain_drop([{"A": r1, "B": r1, "C": r0}], {"A", "B"}); assert e == {"holders": {"A": 1, "B": 1}, "tied": 1}
print("redundancy tests passed")
