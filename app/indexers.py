"""Indexer names: merging two names into one, and noticing when Radarr/Sonarr report a different name for the same
indexer id. Nothing here ever merges on its own. A rename hint only points at a possible rename; the owner decides."""
import logging
from datetime import timedelta
from . import db, prefs, store

log = logging.getLogger("indexwatch")
NOT_MERGEABLE = ("", "(unknown)")
GRACE_DAYS = 3        # an indexer is only hidden after it has been removed or disabled for this long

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
            c.execute("UPDATE OR IGNORE probe_lineup SET name=? WHERE name=?", (new, old))
            c.execute("DELETE FROM probe_lineup WHERE name=?", (old,))                 # both names were in the same check's list
            c.execute("DELETE FROM indexer_retired WHERE name=?", (old,))              # the old name no longer stands on its own
            prefs.merge_into(c, old, new)                                              # price and daily limit follow the name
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
    """items: Radarr/Sonarr's indexer list ([{id, name, enableInteractiveSearch}]), read successfully.
    1. Rename hints: the first time an id is seen only its name is stored. When a known id comes back under another name,
       a hint is recorded. It changes no data.
    2. Indexers that left the list are forgotten here, so deleted ones stop being offered as merge targets.
    3. Whether each name is active, disabled (interactive search off, which is what the checks use) or removed, with the
       last time it was active, so a short outage does not hide anything."""
    ts = store.iso(store.now())
    items = [it for it in (items or []) if isinstance(it.get("id"), int) and not isinstance(it.get("id"), bool) and (it.get("name") or "").strip()]
    for it in items:
        ext, name = it["id"], it["name"].strip()
        prev = db.row("SELECT name FROM indexer_seen WHERE instance=? AND ext_id=?", (slot, ext))
        if not prev:
            db.run("INSERT INTO indexer_seen(instance,ext_id,name) VALUES(?,?,?)", (slot, ext, name))
        elif prev["name"] != name:
            db.run("UPDATE indexer_seen SET name=? WHERE instance=? AND ext_id=?", (name, slot, ext))
            db.run("INSERT OR IGNORE INTO indexer_hint(instance,ext_id,old_name,new_name,noticed_at) VALUES(?,?,?,?,?)",
                   (slot, ext, prev["name"], name, ts))
            log.info("%s: an indexer id now reports a different name; see the Indexers page", slot)
    ids = [it["id"] for it in items]
    db.run("DELETE FROM indexer_seen WHERE instance=?" + (" AND ext_id NOT IN (%s)" % ",".join("?" * len(ids)) if ids else ""), (slot, *ids))
    # activity: a name is active when any entry carrying it has interactive search on (a missing flag counts as on)
    live = {}
    for it in items:
        n = it["name"].strip()
        live[n] = live.get(n, False) or it.get("enableInteractiveSearch") is not False
    old = {r["name"]: r for r in db.rows("SELECT name,state,last_active FROM indexer_status WHERE instance=?", (slot,))}
    from . import lineup
    retired = confirmed_removals()
    for n, active in live.items():
        if active and canon(n) in retired:
            # a confirmed removal that comes back: tracked as active again, and the checks it was away from stay unflagged
            db.run("DELETE FROM indexer_retired WHERE name=?", (canon(n),))
            retired.discard(canon(n))
            log.info("%s: an indexer whose removal was confirmed is back; it is tracked again", slot)
        elif active and n in old and old[n]["state"] != "active":
            lineup.came_back(slot, n, ts)          # an indexer that was missing is back: checks it missed were incomplete
        last = ts if active else (old.get(n) or {}).get("last_active") or ts
        db.run("INSERT INTO indexer_status(instance,name,state,last_active) VALUES(?,?,?,?) "
               "ON CONFLICT(instance,name) DO UPDATE SET state=excluded.state, last_active=excluded.last_active",
               (slot, n, "active" if active else "disabled", last))
    for n in old:
        if n not in live:
            db.run("UPDATE indexer_status SET state='removed' WHERE instance=? AND name=?", (slot, n))
    db.run("INSERT OR IGNORE INTO kv(k,v) VALUES(?,?)", (f"indexer_first:{slot}", ts))

def confirmed_removals():
    """Names (canonical) whose removal or disabling the owner confirmed as deliberate on the Indexers page."""
    return {r["name"] for r in db.rows("SELECT name FROM indexer_retired")}

def confirm_removal(name):
    """The owner says this indexer is gone on purpose: stop waiting the GRACE_DAYS. Only for a name that is removed or
    disabled now. Nothing is deleted: its grabs, check results and stored lists stay, and only how they are read changes."""
    n = canon(name)
    if (activity().get(n) or {}).get("state") not in ("removed", "disabled"):
        return False
    db.run("INSERT OR IGNORE INTO indexer_retired(name,confirmed_at) VALUES(?,?)", (n, store.iso(store.now())))
    log.info("removal of an indexer confirmed by the owner")
    return True

def undo_removal(name):
    return db.run("DELETE FROM indexer_retired WHERE name=?", (canon(name),)).rowcount > 0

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

# ---------------------------------------------------------------------------------------------------------------------
# Active, disabled or removed
# ---------------------------------------------------------------------------------------------------------------------
def activity(now=None):
    """{indexer name: {"state": active|disabled|removed, "hidden": bool}} for every name with history, or {} when it
    cannot be judged safely: an enabled instance's indexer list has never been read, or no name in the history matches a
    name in the live lists (the two may be spelled differently, and everything would look removed).
    A name is active if it is active in ANY enabled instance; an instance that is only paused still counts as present.
    It is hidden only once it has been inactive for GRACE_DAYS. A name that was never seen in a list (it was removed before
    this was recorded) waits GRACE_DAYS from when the lists were first read."""
    now = now or store.now()
    insts = db.rows("SELECT slot, enabled FROM instances WHERE removed=0")
    live = [r["slot"] for r in insts if r["enabled"]]
    if not live:
        return {}
    firsts = []
    for slot in live:
        r = db.row("SELECT v FROM kv WHERE k=?", (f"indexer_first:{slot}",))
        if not r:
            return {}
        firsts.append(store.parse(r["v"]))
    baseline = max(firsts)
    paused = {r["slot"] for r in insts if not r["enabled"]}
    by = {}
    for r in db.rows("SELECT instance,name,state,last_active FROM indexer_status"):
        if r["instance"] not in {x["slot"] for x in insts}:
            continue
        state = "active" if r["instance"] in paused else r["state"]
        cur = by.setdefault(r["name"], {"state": state, "last": r["last_active"]})
        rank = {"active": 0, "disabled": 1, "removed": 2}
        if rank[state] < rank[cur["state"]]:
            cur["state"] = state
        if r["last_active"] and (not cur["last"] or r["last_active"] > cur["last"]):
            cur["last"] = r["last_active"]
    names = data_names()
    if not any(by.get(n, {}).get("state") == "active" for n in names):
        return {}
    retired = confirmed_removals()
    out = {}
    for n in names:
        a = by.get(n)
        state = a["state"] if a else "removed"
        since = store.parse(a["last"]) if a and a["last"] else baseline
        confirmed = state != "active" and n in retired
        out[n] = {"state": state, "confirmed": confirmed,
                  "hidden": state != "active" and (confirmed or now - since >= timedelta(days=GRACE_DAYS))}
    return out
