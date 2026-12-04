import logging, threading, time
from . import config as cfg, db, store

log = logging.getLogger("indexwatch")
stop = threading.Event()
SYNC_NOW = threading.Event()
STATUS = {}   # slot -> {"ok": bool, "at": iso time, "error": text}: shown on the Instances page
THREAD = None       # the background thread, for /health
LAST_SYNC = None    # when the last history sync pass finished (iso), for /health

# ---- after the machine wakes from sleep (or a paused VM resumes) the network and the indexers need a moment
RESUME_JUMP = 30        # seconds between two looks at the clock that mean the machine was not running
RESUME_WAIT = 120       # how long checks are held after that
_clock = {"last": None, "resumed": None}
_clock_lock = threading.Lock()

def tick(now=None):
    """Look at the wall clock. Returns True while checks should be held because the machine has only just woken."""
    now = time.time() if now is None else now
    with _clock_lock:
        last = _clock["last"]
        if last is not None and now - last > RESUME_JUMP:
            _clock["resumed"] = now
            log.info("the clock jumped %d seconds (sleep or pause): checks wait %d seconds", now - last, RESUME_WAIT)
        _clock["last"] = now
        return _clock["resumed"] is not None and now - _clock["resumed"] < RESUME_WAIT

def _watch_clock():
    while not stop.wait(5):
        tick()

def alive():
    return bool(THREAD and THREAD.is_alive())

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
    global LAST_SYNC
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
            LAST_SYNC = store.iso(store.now())
        try:
            _expire_orphans(clients)
            store.reconcile_probes()           # no searching for a download that already failed
            if tick():                         # just woke up: hold the checks
                stop.wait(5)
                continue
            store.skip_late_early()
            slots = list(clients)
            again = store.next_rerun(slots)    # "Run check again" goes first: someone is waiting for it
            if again:
                store.run_rerun(clients[again["instance"]], again)
                continue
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
    global THREAD
    THREAD = threading.Thread(target=_loop, args=(clients,), daemon=True, name="worker")
    THREAD.start()
    threading.Thread(target=_watch_clock, daemon=True, name="clock").start()
