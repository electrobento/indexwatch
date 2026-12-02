"""Indexer names: merging two names into one, and noticing when Radarr/Sonarr report a different name for the same
indexer id. Nothing here ever merges on its own. A rename hint only points at a possible rename; the owner decides."""
import logging
from . import db, store

log = logging.getLogger("indexwatch")
NOT_MERGEABLE = ("", "(unknown)")

# ---------------------------------------------------------------------------------------------------------------------
# Names the data is stored under
# ---------------------------------------------------------------------------------------------------------------------
def alias_map():
    return {r["old"]: r["new"] for r in db.rows("SELECT old, new FROM indexer_alias")}

def canon(name, aliases=None):
    """The name an indexer is recorded under now: follows the merges the owner made. A merged name keeps mapping to its
    target, so grabs and checks that still arrive under the old spelling land in the right place."""
    if not name:
        return name
    aliases = alias_map() if aliases is None else aliases
    for _ in range(10):                      # merges are kept cycle-free; the cap is only a safety net
        nxt = aliases.get(name)
        if not nxt or nxt == name:
            break
        name = nxt
    return name

def data_names():
    """Every indexer name that has grabs or check results."""
    rows = db.rows("SELECT indexer AS n FROM grabs WHERE indexer IS NOT NULL AND indexer<>'' "
                   "UNION SELECT indexer FROM candidates WHERE indexer IS NOT NULL AND indexer<>''")
    return sorted({r["n"] for r in rows}, key=str.lower)

def current_names():
    """Names Radarr/Sonarr report right now for their indexers (as last seen)."""
    return {r["name"] for r in db.rows("SELECT DISTINCT name FROM indexer_seen")}

def known_names():
    """Every name IndexWatch has met: with data, reported by Radarr/Sonarr now, or part of an earlier merge."""
    old_new = db.rows("SELECT old, new FROM indexer_alias")
    return set(data_names()) | current_names() | {r["old"] for r in old_new} | {r["new"] for r in old_new}

def targets(old):
    """Names that `old` can be merged into: every other known name."""
    return sorted(known_names() - {old} - set(NOT_MERGEABLE), key=str.lower)

def counts(name):
    g = db.row("SELECT count(*) n FROM grabs WHERE indexer=?", (name,))["n"]
    c = db.row("SELECT count(*) n FROM candidates WHERE indexer=?", (name,))["n"]
    return {"grabs": g, "candidates": c}

def options():
    """Names for the pick step, each with how much is recorded under it. `data` marks names that can be merged away."""
    g = {r["indexer"]: r["n"] for r in db.rows("SELECT indexer, count(*) n FROM grabs WHERE indexer IS NOT NULL AND indexer<>'' GROUP BY indexer")}
    have = set(data_names())
    def label(n):
        if n in have:
            return f"{n} ({g.get(n, 0)} grab{'' if g.get(n, 0) == 1 else 's'})" if g.get(n) else f"{n} (check results only)"
        return f"{n} (no history yet)"
    names = sorted(known_names() - set(NOT_MERGEABLE), key=str.lower)
    return [{"name": n, "label": label(n), "data": n in have} for n in names]

def has_data(name):
    n = counts(name)
    return bool(n["grabs"] or n["candidates"])

# ---------------------------------------------------------------------------------------------------------------------
# Merging
# ---------------------------------------------------------------------------------------------------------------------
def check_merge(old, new):
    """Returns an error text, or None when merging `old` into `new` is allowed."""
    if old in NOT_MERGEABLE or new in NOT_MERGEABLE:
        return "Choose two indexers."
    if old == new:
        return "Choose a different indexer to merge into."
    if not has_data(old):
        return f"There is nothing recorded under “{old}” to merge."
    if new not in known_names():
        return f"“{new}” is not an indexer IndexWatch knows."
    return None

def merge(old, new):
    """Record everything stored under `old` as `new`, and remember the pairing so later rows follow. One transaction:
    all of it happens or none of it. Returns the number of grabs and check results that moved."""
    err = check_merge(old, new)
    if err:
        raise ValueError(err)
    with db._lock:
        c = db._conn
        try:
            g = c.execute("UPDATE grabs SET indexer=? WHERE indexer=?", (new, old)).rowcount
            k = c.execute("UPDATE candidates SET indexer=? WHERE indexer=?", (new, old)).rowcount
            c.execute("DELETE FROM indexer_alias WHERE old=?", (new,))                 # the target is the live name again
            c.execute("UPDATE indexer_alias SET new=? WHERE new=?", (new, old))        # earlier merges into `old` now lead to `new`
            c.execute("INSERT INTO indexer_alias(old,new,merged_at) VALUES(?,?,?) "
                      "ON CONFLICT(old) DO UPDATE SET new=excluded.new, merged_at=excluded.merged_at",
                      (old, new, store.iso(store.now())))
            c.execute("DELETE FROM indexer_alias WHERE old=new")
            c.execute("UPDATE indexer_hint SET dismissed=1 WHERE old_name=?", (old,))
            c.commit()
        except Exception:
            c.rollback()
            raise
    log.info("indexer merged: %d grabs and %d check results moved to another name", g, k)
    return {"grabs": g, "candidates": k}

def aliases():
    return db.rows("SELECT old, new, merged_at FROM indexer_alias ORDER BY new COLLATE NOCASE, old COLLATE NOCASE")

def forget_alias(old):
    """Stop mapping a name. Rows already merged stay merged; only new rows arriving under `old` are kept under `old`."""
    db.run("DELETE FROM indexer_alias WHERE old=?", (old,))

# ---------------------------------------------------------------------------------------------------------------------
# Rename hints
# ---------------------------------------------------------------------------------------------------------------------
def sync_names(slot, items):
    """items: Radarr/Sonarr's indexer list ([{id, name}]). The first time an id is seen only its name is stored. When a
    known id comes back under another name, a hint is recorded. It changes no data."""
    ts = store.iso(store.now())
    for it in items or []:
        ext, name = it.get("id"), (it.get("name") or "").strip()
        if not isinstance(ext, int) or isinstance(ext, bool) or not name:
            continue
        prev = db.row("SELECT name FROM indexer_seen WHERE instance=? AND ext_id=?", (slot, ext))
        if not prev:
            db.run("INSERT INTO indexer_seen(instance,ext_id,name) VALUES(?,?,?)", (slot, ext, name))
        elif prev["name"] != name:
            db.run("UPDATE indexer_seen SET name=? WHERE instance=? AND ext_id=?", (name, slot, ext))
            db.run("INSERT OR IGNORE INTO indexer_hint(instance,ext_id,old_name,new_name,noticed_at) VALUES(?,?,?,?,?)",
                   (slot, ext, prev["name"], name, ts))
            log.info("%s: an indexer id now reports a different name; see the Indexers page", slot)

def open_hints():
    """Hints still worth showing: not dismissed, the old name still has data to merge, and the instance still exists. A hint
    names the id's CURRENT name, so an id renamed twice before anyone looked is one hint, and an id renamed back is none."""
    live = {r["slot"]: r["name"] for r in db.rows("SELECT slot,name FROM instances WHERE removed=0")}
    out, seen = [], set()
    for h in db.rows("SELECT * FROM indexer_hint WHERE dismissed=0 ORDER BY id DESC"):
        cur = db.row("SELECT name FROM indexer_seen WHERE instance=? AND ext_id=?", (h["instance"], h["ext_id"]))
        if h["instance"] not in live or not cur or cur["name"] == h["old_name"]:
            continue
        key = (h["old_name"], cur["name"])
        if key in seen or h["old_name"] in NOT_MERGEABLE or not has_data(h["old_name"]):
            continue
        seen.add(key)
        out.append({**h, "new_name": cur["name"], "instance_name": live[h["instance"]], "counts": counts(h["old_name"])})
    return out

def dismiss_hint(hid):
    db.run("UPDATE indexer_hint SET dismissed=1 WHERE id=?", (hid,))
