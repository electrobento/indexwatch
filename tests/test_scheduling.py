"""Changing the check times in Settings must not add or remove checks on grabs that already exist."""
import os, sys, tempfile
ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
sys.path.insert(0, ROOT)
os.environ["DATA_DIR"] = tempfile.mkdtemp()
ok = []
def check(c, msg):
    ok.append(bool(c)); print(("PASS " if c else "FAIL ") + msg)
from datetime import timedelta
from app import config as cfg, db, store
db.init()
labels = lambda gid: sorted(r["label"] for r in db.rows("SELECT label FROM probes WHERE grab_id=?", (gid,)))
def grab(n, age_min, kind="single"):
    g = dict(source="sonarr", instance="sonarr", media_id=n, media_title=f"Show {n}", download_id=f"d{n}", release_title=f"Rel.{n}",
             indexer="IdxA", grabbed_at=store.iso(store.now() - timedelta(minutes=age_min)), kind=kind)
    gid, gat, created = store.upsert_grab(g)
    store.ensure_probes(gid, gat, kind, created)
    return gid, gat, created

cfg.OFFSETS = [("5m", 300), ("24h", 86400)]
g1, gat1, c1 = grab(1, 10)                           # 10 minutes old: well inside the 15 minute grace window
check(c1 and labels(g1) == ["24h", "5m"], "a new grab gets the checks from the current settings (5m, 24h)")

cfg.OFFSETS = [("1m", 60), ("24h", 86400)]           # the setting is changed a few minutes later
for _ in range(3):                                   # three more syncs see the same grab again
    gid, gat, created = grab(1, 10)
    check(gid == g1 and not created, "the sync recognises the existing grab")
check(labels(g1) == ["24h", "5m"], "existing grab keeps its checks: no 1m added, 5m not removed (the reported bug)")
g2, _, c2 = grab(2, 3)
check(c2 and labels(g2) == ["1m", "24h"], "a grab made after the change uses the new times (1m, 24h)")

# a grab that has no checks at all (old, found by a backfill) is skipped as too late, and stays that way
cfg.OFFSETS = [("1m", 60), ("5m", 300)]
g3, _, c3 = grab(3, 600)
check(c3 and labels(g3) == [], "an old grab is recorded without checks (too late for any of them)")
cfg.OFFSETS = [("1m", 60), ("24h", 86400)]
g3b, gat3, c3b = grab(3, 600)
check(g3b == g3 and labels(g3) == ["24h"], "a grab with no checks at all is scheduled when its time is still ahead (24h)")
cfg.OFFSETS = [("1m", 60), ("5m", 300), ("12h", 43200)]
grab(3, 600)
check(labels(g3) == ["24h"], "...and once it has a check it is left alone")

# packs are never scheduled
g4, _, _ = grab(4, 1, kind="pack")
check(labels(g4) == [], "packs get no checks")
print(f"{sum(ok)}/{len(ok)} checks passed"); sys.exit(0 if all(ok) else 1)
