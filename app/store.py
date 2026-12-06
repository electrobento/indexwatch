import json, logging, os, re
from zoneinfo import ZoneInfo
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from . import config as cfg, db, indexers

log = logging.getLogger("indexwatch")
FMT = "%Y-%m-%dT%H:%M:%SZ"

def now():
    return datetime.now(timezone.utc)

def iso(dt):
    return dt.strftime(FMT)

def parse(ts):
    ts = re.sub(r"\.\d+", "", ts).replace("Z", "+00:00")
    return datetime.fromisoformat(ts).astimezone(timezone.utc)

def _load_tz():
    name = (os.environ.get("TZ") or "UTC").strip().lstrip(":")
    try:
        return ZoneInfo(name), name
    except Exception:
        log.warning("TZ '%s' is not a valid timezone name (use e.g. America/Denver); showing UTC", name)
        return timezone.utc, "UTC"

TZ, TZ_NAME = _load_tz()

def set_tz(name):
    """Apply the timezone chosen in the settings. Returns False (and keeps the current one) if the name is invalid."""
    global TZ, TZ_NAME
    name = (name or "UTC").strip().lstrip(":")
    try:
        TZ, TZ_NAME = ZoneInfo(name), name
        return True
    except Exception:
        log.warning("'%s' is not a valid timezone name (use e.g. America/Denver); keeping %s", name, TZ_NAME)
        return False

CLOCK = "24h"      # how the pages show times: "24h" (20:50) or "12h" (8:50 PM). Exports and the log always use 24-hour time.

def set_clock(v):
    global CLOCK
    CLOCK = "12h" if v == "12h" else "24h"

def local(ts):
    """UTC ISO string from the database -> 'YYYY-MM-DD HH:MM' (or 'YYYY-MM-DD h:MM AM/PM') in the configured timezone."""
    if not ts:
        return ""
    try:
        d = parse(ts).astimezone(TZ)
    except Exception:
        return str(ts)
    if CLOCK == "12h":
        return f"{d:%Y-%m-%d} {d.hour % 12 or 12}:{d:%M} {'AM' if d.hour < 12 else 'PM'}"
    return d.strftime("%Y-%m-%d %H:%M")

def tz_abbrev():
    return now().astimezone(TZ).strftime("%Z") or TZ_NAME

def ep_label(e):
    e = e or {}
    return f"S{(e.get('seasonNumber') or 0):02d}E{(e.get('episodeNumber') or 0):02d}"

def cf_names(formats):
    """The custom format names Radarr/Sonarr matched, as stored (a JSON list), or None when the record carries none at all.
    They send either objects with a name (history, search results) or plain names (some webhooks)."""
    if not isinstance(formats, list):
        return None
    names = [(f.get("name") if isinstance(f, dict) else f) for f in formats]
    return json.dumps([str(n) for n in names if n not in (None, "")][:50])

def upsert_grab(g):
    """Returns (grab_id, grabbed_at_iso, created). Webhook and history sync both land here.
    A grab is identified by its download id (a season pack = many history rows, one download id)."""
    ex = None
    if g.get("download_id"):
        ex = db.row("SELECT id, grabbed_at FROM grabs WHERE source=? AND instance=? AND download_id=?",
                    (g["source"], g["instance"], g["download_id"]))
    if not ex:
        # Same release name within 15 minutes, for a record that has no download id (a webhook can arrive without one).
        # Two grabs that both have download ids are different downloads: after a failed download Sonarr/Radarr often grab
        # the same release from another indexer, and that retry is a grab of its own.
        ex = db.row("SELECT id, grabbed_at, download_id FROM grabs WHERE source=? AND instance=? AND release_title=? "
                    "AND ABS(strftime('%s',grabbed_at)-strftime('%s',?))<900 "
                    "AND (? IS NULL OR download_id IS NULL OR download_id='') ORDER BY id LIMIT 1",
                    (g["source"], g["instance"], g.get("release_title"), g["grabbed_at"], g.get("download_id") or None))
        if ex and g.get("download_id") and not ex["download_id"]:
            db.run("UPDATE grabs SET download_id=? WHERE id=?", (g["download_id"], ex["id"]))   # so its outcome lands here
    if ex:
        if g.get("cf_names") is not None:        # a webhook grab gets them when history sync sees it, if the webhook had none
            db.run("UPDATE grabs SET cf_names=? WHERE id=? AND cf_names IS NULL", (g["cf_names"], ex["id"]))
        if g.get("quality_profile"):
            db.run("UPDATE grabs SET quality_profile=? WHERE id=? AND quality_profile IS NULL AND grabbed_at >= "
                   "COALESCE((SELECT v FROM kv WHERE k='quality_profile_since'),'')", (g["quality_profile"], ex["id"]))
        return ex["id"], ex["grabbed_at"], False
    g = {**g, "indexer": indexers.canon(g.get("indexer"))}      # a name the owner merged keeps landing under its new name
    cur = db.run("INSERT INTO grabs(source,instance,media_id,media_title,download_id,release_title,indexer,size,quality,"
                 "cf_score,grabbed_at,kind,quality_profile,cf_names) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                 (g["source"], g["instance"], g["media_id"], g.get("media_title"), g.get("download_id"), g.get("release_title"),
                  g.get("indexer"), g.get("size"), g.get("quality"), g.get("cf_score"), g["grabbed_at"],
                  g.get("kind", "single"), g.get("quality_profile"), g.get("cf_names")))
    return cur.lastrowid, g["grabbed_at"], True

def ensure_probes(grab_id, grabbed_at, kind, created):
    """Schedule the checks for a grab the first time it is seen. A grab that already has checks keeps exactly those,
    so changing the check times in Settings only affects new grabs, as the page says. (A grab with no checks at all,
    such as an old one found by a backfill, is looked at again each sync; it stays too late for any of them.)"""
    if created or not db.row("SELECT 1 FROM probes WHERE grab_id=?", (grab_id,)):
        schedule_probes(grab_id, grabbed_at, kind)

def schedule_probes(grab_id, grabbed_at, kind="single"):
    if kind == "pack":
        return  # packs and multi-episode releases are recorded but not compared
    base = parse(grabbed_at)
    oldest_ok = now() - timedelta(minutes=cfg.PROBE_GRACE_MIN)
    for label, secs in cfg.OFFSETS:
        due = base + timedelta(seconds=secs)
        if due < oldest_ok:
            continue  # too late to mean "label after the grab"
        db.run("INSERT OR IGNORE INTO probes(grab_id,label,due_at) VALUES(?,?,?)", (grab_id, label, iso(due)))

def _grab_from_history(src, inst, r, eps, profiles=None):
    profiles = profiles or {}
    d = r.get("data") or {}
    base = dict(source=src, instance=inst, download_id=r.get("downloadId"), release_title=r.get("sourceTitle"),
                indexer=d.get("indexer"), size=int(d["size"]) if str(d.get("size", "")).isdigit() else None,
                quality=((r.get("quality") or {}).get("quality") or {}).get("name"),
                cf_score=r.get("customFormatScore"), cf_names=cf_names(r.get("customFormats")),
                grabbed_at=iso(parse(r["date"])), kind="single")
    if src == "radarr":
        m = r.get("movie") or {}
        if not r.get("movieId"):
            return None
        return {**base, "media_id": r["movieId"], "media_title": f"{m.get('title')} ({m.get('year')})",
                "quality_profile": profiles.get(m.get("qualityProfileId"))}
    if not r.get("episodeId"):
        return None
    s, e = r.get("series") or {}, r.get("episode") or {}
    base["quality_profile"] = profiles.get(s.get("qualityProfileId"))
    n = len(eps.get(r.get("downloadId") or r.get("sourceTitle"), ()))
    if n > 1:
        return {**base, "media_id": r["episodeId"], "kind": "pack",
                "media_title": f"{s.get('title')} S{(e.get('seasonNumber') or 0):02d} pack ({n} episodes)"}
    return {**base, "media_id": r["episodeId"], "media_title": f"{s.get('title')} {ep_label(e)}"}

def quality_profiles(client):
    """{profile id: name} for the instance, or {} if it cannot be read (the profile is a nice-to-have)."""
    if not hasattr(client, "quality_profiles"):
        return {}
    try:
        return {p.get("id"): p.get("name") for p in client.quality_profiles() or [] if isinstance(p, dict) and p.get("name")}
    except Exception as e:
        log.info("%s: quality profiles not read (%s)", getattr(client, "name", "?"), type(e).__name__)
        return {}

def sync_history(client):
    src, inst = client.app, client.name
    ikey = f"initialized:{src}:{inst}"
    first = db.row("SELECT v FROM kv WHERE k=?", (ikey,)) is None
    cutoff = now() - timedelta(days=cfg.BACKFILL_DAYS if first else cfg.SYNC_LOOKBACK_DAYS)
    events, page = [], 1
    while True:
        data = client.history(page)
        recs = data.get("records") or []
        old = False
        for r in recs:
            if parse(r["date"]) < cutoff:
                old = True
            else:
                events.append(r)
        if old or not recs or page * data.get("pageSize", 200) >= data.get("totalRecords", 0):
            break
        page += 1
    events.sort(key=lambda r: r["date"])
    eps = defaultdict(set)  # grab key -> episode ids (Sonarr writes one history row per episode)
    for r in events:
        if (r.get("eventType") or "").lower() == "grabbed":
            eps[r.get("downloadId") or r.get("sourceTitle")].add(r.get("episodeId"))
    profiles = quality_profiles(client) if events else {}
    n_new = 0
    for r in events:
        et = (r.get("eventType") or "").lower()
        if et == "grabbed":
            g = _grab_from_history(src, inst, r, eps, profiles)
            if g:
                gid, gat, created = upsert_grab(g)
                ensure_probes(gid, gat, g["kind"], created)
                n_new += created
        elif et in ("downloadfolderimported", "downloadfailed", "downloadignored") and r.get("downloadId"):
            outcome = {"downloadfolderimported": "imported", "downloadfailed": "failed",
                       "downloadignored": "ignored"}[et]
            db.run("UPDATE grabs SET outcome=?, outcome_at=? WHERE source=? AND instance=? AND download_id=?",
                   (outcome, iso(parse(r["date"])), src, inst, r["downloadId"]))
    db.run("INSERT OR REPLACE INTO kv VALUES(?,'1')", (ikey,))
    reconcile_probes()
    log.info("%s/%s history sync: %d events scanned, %d new grabs", src, inst, len(events), n_new)

REMOVED_AFTER = timedelta(hours=1)   # a grab this old that is not in the queue and has no outcome was removed by hand

def sync_queue(client):
    """Radarr/Sonarr write nothing to their history when a download is removed from the queue without blocklisting it,
    so such a grab would stay "pending" forever. After the history sync, read the queue: a pending grab older than an hour
    whose download is no longer in it becomes "removed". If its download shows up in the queue again it goes back to
    pending, and an import or failure that history reports later always wins (the history sync sets the outcome by
    download id). Only a complete read of the queue is used; on any error nothing changes. Returns (removed, put back)."""
    src, inst = client.app, client.name
    ids, page = set(), 1
    while True:
        data = client.queue(page)
        recs = data.get("records")
        if not isinstance(recs, list):
            raise ValueError("queue answer has no records")
        ids.update(str(r.get("downloadId")).upper() for r in recs if r.get("downloadId"))
        total = data.get("totalRecords") or 0
        if not recs or page * (data.get("pageSize") or 200) >= total:
            break
        page += 1
    cutoff = iso(now() - REMOVED_AFTER)
    removed = back = 0
    for g in db.rows("SELECT id, download_id, outcome FROM grabs WHERE source=? AND instance=? AND outcome IN ('pending','removed') "
                     "AND download_id IS NOT NULL AND download_id<>'' AND grabbed_at<?", (src, inst, cutoff)):
        queued = str(g["download_id"]).upper() in ids
        if g["outcome"] == "pending" and not queued:
            db.run("UPDATE grabs SET outcome='removed', outcome_at=? WHERE id=? AND outcome='pending'", (iso(now()), g["id"]))
            removed += 1
        elif g["outcome"] == "removed" and queued:
            db.run("UPDATE grabs SET outcome='pending', outcome_at=NULL WHERE id=? AND outcome='removed'", (g["id"],))
            back += 1
    if removed or back:
        log.info("%s/%s queue: %d grabs removed from the queue, %d back in it", src, inst, removed, back)
    return removed, back

def reconcile_probes():
    """A grab whose download failed earns no credit in any check-based number (its retry, a new grab, stands for the
    episode), so searching for it again only spends the indexers' API calls: its checks that have not run yet are skipped.
    If a grab stops being failed (for example it is imported by hand later), they go back to waiting. Safe to run any time."""
    a = db.run("UPDATE probes SET status='skipped', error='download failed' WHERE status='scheduled' AND grab_id IN "
               "(SELECT id FROM grabs WHERE outcome='failed')").rowcount
    b = db.run("UPDATE probes SET status='scheduled', error=NULL WHERE status='skipped' AND error='download failed' AND grab_id IN "
               "(SELECT id FROM grabs WHERE outcome<>'failed')").rowcount
    if a or b:
        log.info("checks for failed downloads: %d skipped, %d put back", a, b)
    return a, b

LATE_ERROR = "too late"

def skip_late_early():
    """The early check says what was on offer soon after the grab. If it could not run within the grace period (the machine
    slept, IndexWatch was stopped), running it later would be recorded under a time it does not describe: skip it."""
    if len(cfg.OFFSETS) < 2:
        return 0
    n = db.run("UPDATE probes SET status='skipped', error=? WHERE status='scheduled' AND label=? AND due_at<?",
               (f"{LATE_ERROR}: it could not run within {cfg.PROBE_GRACE_MIN} minutes of its time", cfg.OFFSETS[0][0],
                iso(now() - timedelta(minutes=cfg.PROBE_GRACE_MIN)))).rowcount
    if n:
        log.info("%d early check%s skipped: too late to run", n, "" if n == 1 else "s")
    return n

def _store_results(client, pid, results, lineup):
    """Replace what is recorded for one check with these search results and this indexer list."""
    db.run("DELETE FROM candidates WHERE probe_id=?", (pid,))
    aliases = indexers.alias_map()
    for r in results:
        pack = 1 if (r.get("fullSeason") or len(r.get("episodeNumbers") or []) > 1) else 0
        db.run("INSERT INTO candidates(probe_id,guid,indexer,title,quality,quality_weight,cf_score,size,age_hours,"
               "rejections,is_pack,cf_names) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
               (pid, r.get("guid"), indexers.canon(r.get("indexer"), aliases), r.get("title"),
                ((r.get("quality") or {}).get("quality") or {}).get("name"),
                r.get("qualityWeight") or 0, r.get("customFormatScore") or 0, r.get("size"),
                r.get("ageHours"), json.dumps(r.get("rejections") or []), pack, cf_names(r.get("customFormats"))))
    db.run("DELETE FROM probe_lineup WHERE probe_id=?", (pid,))
    if lineup is not None:
        from . import lineup as lineupmod
        lineupmod.add_failing(client, lineup)        # failures this very search ran into
        answered = {indexers.canon(r.get("indexer"), aliases) for r in results}
        for n, st in lineup.items():                 # an indexer that returned results was reachable, whatever the health
            if st == "failing" and n in answered:    # message says (it can lag, or name a different query that failed)
                lineup[n] = "active"
        lineupmod.record(pid, client.name, lineup)

def request_rerun(pid):
    db.run("UPDATE probes SET rerun_requested=?, rerun_error=NULL WHERE id=? AND status IN ('done','error')", (iso(now()), pid))

def next_rerun(slots):
    if not slots:
        return None
    return db.row("SELECT p.id,p.label,g.media_id,g.instance FROM probes p JOIN grabs g ON g.id=p.grab_id "
                  "WHERE p.rerun_requested IS NOT NULL AND g.instance IN (%s) ORDER BY p.rerun_requested LIMIT 1"
                  % ",".join("?" * len(slots)), tuple(slots))

def run_rerun(client, p):
    """"Run check again": search once more and overwrite that check. The old results stay unless the new search works."""
    from . import lineup as lineupmod
    def give_up(why):
        db.run("UPDATE probes SET rerun_requested=NULL, rerun_error=? WHERE id=?", (why[:300], p["id"]))
    try:
        lineup = lineupmod.read(client) if hasattr(client, "indexers") else None
        over = lineup is not None and lineupmod.over_limit(lineup)
        if over:
            return give_up(f"{lineupmod.LIMIT_ERROR}: {over[0]} (limit {over[1]} a day)")
        results = client.releases(p["media_id"])
    except Exception as e:
        log.warning("rerun of probe %s failed: %s", p["id"], e)
        return give_up(str(e))
    _store_results(client, p["id"], results, lineup)
    ts = iso(now())
    db.run("UPDATE probes SET status='done', ran_at=?, rerun_at=?, rerun_requested=NULL, rerun_error=NULL, error=NULL, "
           "flag_reviewed=NULL WHERE id=?",         # new results: a review of the old ones no longer applies
           (ts, ts, p["id"]))
    log.info("probe %s (%s) run again, %d candidates", p["id"], p["label"], len(results))

def run_probe(client, p):
    from . import lineup as lineupmod
    lineup = lineupmod.read(client) if hasattr(client, "indexers") else None   # the indexer list right now (no indexer API calls)
    if lineup is not None:
        over = lineupmod.over_limit(lineup)
        if over:
            db.run("UPDATE probes SET status='skipped', error=? WHERE id=?",
                   (f"{lineupmod.LIMIT_ERROR}: {over[0]} (limit {over[1]} a day)", p["id"]))
            log.info("probe %s skipped: an indexer reached its daily check limit", p["id"])
            return
    db.run("UPDATE probes SET status='running', attempts=attempts+1 WHERE id=?", (p["id"],))
    try:
        results = client.releases(p["media_id"])
    except Exception as e:
        log.warning("probe %s failed: %s", p["id"], e)
        if p["attempts"] + 1 >= 3:
            db.run("UPDATE probes SET status='error', error=? WHERE id=?", (str(e)[:300], p["id"]))
        else:
            db.run("UPDATE probes SET status='scheduled', due_at=?, error=? WHERE id=?",
                   (iso(now() + timedelta(minutes=5)), str(e)[:300], p["id"]))
        return
    _store_results(client, p["id"], results, lineup)
    db.run("UPDATE probes SET status='done', ran_at=?, error=NULL WHERE id=?", (iso(now()), p["id"]))
    log.info("probe %s (%s) stored %d candidates", p["id"], p["label"], len(results))

def sync_indexers(client):
    """Remember each indexer's id and name, so a rename shows up as a hint on the Indexers page."""
    indexers.sync_names(client.name, client.indexers())

def instance_names():
    return {r["slot"]: r["name"] for r in db.rows("SELECT slot,name FROM instances")}

def client_names():
    return sorted({r["name"] for r in db.rows("SELECT name FROM instances")}, key=str.lower)
