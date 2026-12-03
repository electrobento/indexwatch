import logging, threading, time
from . import config as cfg, db, store

log = logging.getLogger("indexwatch")
stop = threading.Event()
SYNC_NOW = threading.Event()
STATUS = {}   # slot -> {"ok": bool, "at": iso time, "error": text}: shown on the Instances page

def request_sync():
    """Run the history sync on the next pass (used when an instance is added or changed)."""
    SYNC_NOW.set()

def _short(e):
    return f"{type(e).__name__}: {str(e)[:160]}"

def _expire_orphans(clients):
    """Checks belonging to an instance that is gone can never run. Those of a merely disabled instance wait."""
    parked = [r["slot"] for r in db.rows("SELECT slot FROM instances WHERE enabled=0 AND removed=0")]
    keep = list(clients) + parked
    if keep:
        db.run("UPDATE probes SET status='error', error='instance is not configured' WHERE status='scheduled' AND grab_id IN "
               "(SELECT id FROM grabs WHERE instance NOT IN (%s))" % ",".join("?" * len(keep)), keep)

def _loop(clients):
    last_sync = 0.0
    while not stop.is_set():
        if SYNC_NOW.is_set() or time.time() - last_sync >= cfg.SYNC_MINUTES * 60:
            SYNC_NOW.clear()
            last_sync = time.time()
            for c in list(clients.values()):  # one app being down must not block the other
                try:
                    store.sync_history(c)
                    STATUS[c.name] = {"ok": True, "at": store.iso(store.now()), "error": ""}
                    try:
                        store.sync_indexers(c)         # only feeds the rename hints: a failure here must not mark the sync as failed
                    except Exception as e:
                        log.warning("%s/%s indexer list not read: %s", c.app, c.name, _short(e))
                except Exception as e:
                    log.exception("%s/%s history sync failed", c.app, c.name)
                    STATUS[c.name] = {"ok": False, "at": store.iso(store.now()), "error": _short(e)}
        try:
            _expire_orphans(clients)
            store.reconcile_probes()           # no searching for a download that already failed
            slots = list(clients)
            due = db.row("SELECT p.id,p.label,p.attempts,g.media_id,g.source,g.instance FROM probes p JOIN grabs g ON g.id=p.grab_id "
                         "WHERE p.status='scheduled' AND p.due_at<=? AND g.instance IN (%s) ORDER BY p.due_at LIMIT 1"
                         % ",".join("?" * len(slots)), (store.iso(store.now()), *slots)) if slots else None
            if due:
                c = clients.get(due["instance"])
                if c:
                    store.run_probe(c, due)
                continue
        except Exception:
            log.exception("worker error")
        stop.wait(10)

def start(clients):
    if cfg.DEMO:
        return          # the demo never syncs or searches anything
    threading.Thread(target=_loop, args=(clients,), daemon=True, name="worker").start()
