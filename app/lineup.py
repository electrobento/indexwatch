"""The indexer list at each check, and what it says about the check.

Right before every check IndexWatch reads the instance's indexer list (and its health messages) and stores it with the
check. Reading them costs no indexer API calls: only Radarr/Sonarr answer.

Incomplete checks. NZBHydra2 removes an indexer from Radarr/Sonarr when it disables it, on purpose or after errors, and
Prowlarr switches its search off. Either way the indexer is simply absent from that check. The only thing that tells an
outage from a deliberate change is whether the indexer comes back: if an indexer that was missing (or not searchable) at a
check is active again within GRACE_DAYS, the check is flagged as incomplete after the fact. Until then it is "waiting".
An indexer Radarr/Sonarr report as unavailable because of failures (their own backoff) flags the check straight away.
Nothing is ever excluded automatically: the owner decides on the Grabs page.

Daily check limits. Every check searches every active indexer of its instance, so a check counts against each indexer that
was active in it. A check that would take an indexer over its limit for the last 24 hours is skipped."""
import logging, re
from datetime import timedelta
from . import db, indexers, store

log = logging.getLogger("indexwatch")
GRACE_DAYS = indexers.GRACE_DAYS
MISSING = ("removed", "disabled")
LIMIT_ERROR = "daily check limit reached"

# ---------------------------------------------------------------------------------------------------------------------
# Reading the list at check time
# ---------------------------------------------------------------------------------------------------------------------
ALL_FAILING = "*"      # Radarr/Sonarr say every indexer is unavailable, without naming them

def failing_names(health):
    """Names Radarr/Sonarr say are unavailable because of failures, from /api/v3/health. Their message is
    "Indexers unavailable due to failures: A, B" (or "... for more than 6 hours: A, B")."""
    out = set()
    for h in health or []:
        if not isinstance(h, dict) or "indexer" not in str(h.get("source") or "").lower() or "status" not in str(h.get("source") or "").lower():
            continue
        msg = str(h.get("message") or "")
        if msg.lower().startswith("all indexers are unavailable"):
            out.add(ALL_FAILING)
        elif ":" in msg:
            out |= {n.strip() for n in msg.rsplit(":", 1)[1].split(",") if n.strip()}
    return out

def read(client):
    """Read the indexer list now (this also updates the active/removed states and notices indexers that came back).
    Returns {canonical name: active | failing | removed | disabled}, or None when the list could not be read.
    Removed and disabled names are only included when they were active within the last GRACE_DAYS: an indexer gone for
    longer is a settled change, not something missing from this check."""
    try:
        items = client.indexers()
    except Exception as e:
        log.info("%s: indexer list not read before a check (%s)", getattr(client, "name", "?"), type(e).__name__)
        return None
    indexers.sync_names(client.name, items)
    aliases = indexers.alias_map()
    recent = store.iso(store.now() - timedelta(days=GRACE_DAYS))
    retired = indexers.confirmed_removals()       # gone on purpose (confirmed on the Indexers page): not missing from this check
    out = {}
    for r in db.rows("SELECT name,state,last_active FROM indexer_status WHERE instance=?", (client.name,)):
        n = indexers.canon(r["name"], aliases)
        if r["state"] == "active":
            st = "active"
        elif r["last_active"] and r["last_active"] >= recent and n not in retired:
            st = r["state"]
        else:
            continue
        rank = {"active": 0, "disabled": 1, "removed": 2}
        if n not in out or rank[st] < rank[out[n]]:        # the same name listed twice: the best state wins
            out[n] = st
    add_failing(client, out)
    return out

def add_failing(client, lineup):
    """Mark the active indexers Radarr/Sonarr currently report as unavailable. Called before and after each search, since
    the search itself can be what runs into the failures. A mark is never taken back."""
    try:
        failing = failing_names(client.health())
    except Exception:
        return
    aliases = indexers.alias_map()
    names = {indexers.canon(n, aliases) for n in failing}
    for n, st in lineup.items():
        if st == "active" and (n in names or ALL_FAILING in failing):
            lineup[n] = "failing"

def record(probe_id, instance, lineup):
    for n, st in (lineup or {}).items():
        db.run("INSERT OR REPLACE INTO probe_lineup(probe_id,instance,name,state) VALUES(?,?,?,?)", (probe_id, instance, n, st))
    bad = sorted(n for n, st in (lineup or {}).items() if st == "failing")
    if bad:
        log.info("check %s flagged incomplete: Radarr/Sonarr report %s as failing", probe_id, ", ".join(bad))

def came_back(instance, name, ts):
    """Called when an indexer turns active again: every check of the last GRACE_DAYS where it was missing is incomplete."""
    since = store.iso(store.parse(ts) - timedelta(days=GRACE_DAYS))
    n = db.run("UPDATE probe_lineup SET returned_at=? WHERE instance=? AND name=? AND state IN ('removed','disabled') "
               "AND returned_at IS NULL AND probe_id IN (SELECT id FROM probes WHERE ran_at>=?)",
               (ts, instance, indexers.canon(name), since)).rowcount
    if n:
        log.info("%s: an indexer that was missing came back; %d check%s flagged incomplete", instance, n, "" if n == 1 else "s")

# ---------------------------------------------------------------------------------------------------------------------
# What the stored lists say
# ---------------------------------------------------------------------------------------------------------------------
def _flag_sql():
    return "(l.state='failing' OR l.returned_at IS NOT NULL)"

def _wait_sql():
    return ("(l.state IN ('removed','disabled') AND l.returned_at IS NULL AND p.ran_at>=? "
            "AND l.name NOT IN (SELECT name FROM indexer_retired))")

def check_flags(probe_ids, now=None):
    """{probe id: {"flag": incomplete | waiting | None, "failing": [...], "returned": [...], "missing": [...], "until": iso}}
    for checks that have a stored list. Checks made before lists were stored are left out."""
    if not probe_ids:
        return {}
    now = now or store.now()
    since = store.iso(now - timedelta(days=GRACE_DAYS))
    out = {}
    retired = indexers.confirmed_removals()
    rows = db.rows("SELECT l.*, p.ran_at, p.flag_reviewed FROM probe_lineup l JOIN probes p ON p.id=l.probe_id WHERE l.probe_id IN (%s) ORDER BY l.name COLLATE NOCASE"
                   % ",".join("?" * len(probe_ids)), list(probe_ids))
    for r in rows:
        d = out.setdefault(r["probe_id"], {"flag": None, "failing": [], "returned": [], "missing": [], "until": None, "n": 0,
                                           "reviewed": r["flag_reviewed"]})
        d["n"] += r["state"] in ("active", "failing")
        if r["state"] == "failing":
            d["failing"].append(r["name"])
        elif r["state"] in MISSING:
            if r["returned_at"]:
                d["returned"].append(r["name"])
            elif r["ran_at"] and r["ran_at"] >= since and r["name"] not in retired:
                d["missing"].append(r["name"])
                d["until"] = store.iso(store.parse(r["ran_at"]) + timedelta(days=GRACE_DAYS))
    for d in out.values():
        d["flag"] = "incomplete" if (d["failing"] or d["returned"]) else ("waiting" if d["missing"] else None)
        if d["flag"] != "incomplete":
            d["reviewed"] = None          # only an incomplete check can be marked as reviewed
    return out

def grab_ids(kind, now=None):
    """Grabs with an incomplete check not yet reviewed (kind "incomplete"), with an incomplete check the owner marked as
    reviewed and no unreviewed one (kind "reviewed"), or with a check still waiting to settle (kind "waiting")."""
    now = now or store.now()
    since = store.iso(now - timedelta(days=GRACE_DAYS))
    flagged = "SELECT DISTINCT p.grab_id FROM probe_lineup l JOIN probes p ON p.id=l.probe_id WHERE p.status='done' AND " + _flag_sql()
    inc = flagged + " AND p.flag_reviewed IS NULL"
    if kind == "incomplete":
        return [r["grab_id"] for r in db.rows(inc)]
    if kind == "reviewed":
        return [r["grab_id"] for r in db.rows(flagged + " AND p.flag_reviewed IS NOT NULL AND p.grab_id NOT IN (" + inc + ")")]
    return [r["grab_id"] for r in db.rows("SELECT DISTINCT p.grab_id FROM probe_lineup l JOIN probes p ON p.id=l.probe_id WHERE p.status='done' AND "
                                          + _wait_sql() + " AND p.grab_id NOT IN (" + inc + ")", (since,))]

def exclude_flagged():
    """Exclude every grab with an incomplete check that was not marked as reviewed. Returns how many were newly excluded."""
    ids = grab_ids("incomplete")
    if not ids:
        return 0
    return db.run("UPDATE grabs SET excluded=1 WHERE excluded=0 AND id IN (%s)" % ",".join("?" * len(ids)), ids).rowcount

# ---------------------------------------------------------------------------------------------------------------------
# Daily check limits
# ---------------------------------------------------------------------------------------------------------------------
def used_today(name, now=None):
    """Checks in the last 24 hours that searched this indexer (it was active in their stored list), any instance."""
    since = store.iso((now or store.now()) - timedelta(hours=24))
    return db.row("SELECT count(*) n FROM probe_lineup l JOIN probes p ON p.id=l.probe_id WHERE l.name=? AND l.state IN ('active','failing') "
                  "AND p.status='done' AND p.ran_at>=?", (name, since))["n"]

def over_limit(lineup, now=None):
    """The first indexer this check would search that has used up its daily limit, as (name, limit), or None."""
    limits = {r["name"]: r["daily_limit"] for r in db.rows("SELECT name,daily_limit FROM indexer_prefs WHERE daily_limit IS NOT NULL")}
    for n in sorted(lineup or {}, key=str.lower):
        if lineup[n] in ("active", "failing") and n in limits and used_today(n, now) >= limits[n]:
            return n, limits[n]
    return None

def limit_usage():
    """{name: checks in the last 24 hours} for the Settings page."""
    since = store.iso(store.now() - timedelta(hours=24))
    return {r["name"]: r["n"] for r in db.rows("SELECT l.name, count(*) n FROM probe_lineup l JOIN probes p ON p.id=l.probe_id WHERE "
                                               "l.state IN ('active','failing') AND p.status='done' AND p.ran_at>=? GROUP BY l.name", (since,))}
