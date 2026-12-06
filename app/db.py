import logging, os, sqlite3, threading, time
from . import config as cfg

log = logging.getLogger("indexwatch")

SCHEMA = """
CREATE TABLE IF NOT EXISTS kv (k TEXT PRIMARY KEY, v TEXT);
CREATE TABLE IF NOT EXISTS grabs (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  source TEXT NOT NULL DEFAULT 'radarr',
  instance TEXT NOT NULL DEFAULT '',
  media_id INTEGER NOT NULL,
  media_title TEXT,
  download_id TEXT,
  release_title TEXT,
  indexer TEXT,
  size INTEGER,
  quality TEXT,
  cf_score INTEGER,
  grabbed_at TEXT NOT NULL,
  outcome TEXT NOT NULL DEFAULT 'pending',
  outcome_at TEXT,
  kind TEXT NOT NULL DEFAULT 'single',
  excluded INTEGER NOT NULL DEFAULT 0,
  quality_profile TEXT,
  cf_names TEXT
);
CREATE INDEX IF NOT EXISTS ix_grabs_dl ON grabs(source, media_id, download_id);
CREATE TABLE IF NOT EXISTS probes (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  grab_id INTEGER NOT NULL REFERENCES grabs(id),
  label TEXT NOT NULL,
  due_at TEXT NOT NULL,
  ran_at TEXT,
  status TEXT NOT NULL DEFAULT 'scheduled',
  attempts INTEGER NOT NULL DEFAULT 0,
  error TEXT,
  flag_reviewed TEXT,
  UNIQUE(grab_id, label)
);
CREATE TABLE IF NOT EXISTS candidates (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  probe_id INTEGER NOT NULL REFERENCES probes(id),
  guid TEXT, indexer TEXT, title TEXT, quality TEXT,
  quality_weight INTEGER, cf_score INTEGER, size INTEGER, age_hours REAL,
  rejections TEXT,
  is_pack INTEGER NOT NULL DEFAULT 0,
  cf_names TEXT
);
CREATE INDEX IF NOT EXISTS ix_cand_probe ON candidates(probe_id);
CREATE TABLE IF NOT EXISTS instances (
  slot TEXT PRIMARY KEY,
  app TEXT NOT NULL,
  name TEXT NOT NULL,
  url TEXT NOT NULL DEFAULT '',
  api_key TEXT NOT NULL DEFAULT '',
  enabled INTEGER NOT NULL DEFAULT 1,
  removed INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS settings (k TEXT PRIMARY KEY, v TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS indexer_alias (
  old TEXT PRIMARY KEY,
  new TEXT NOT NULL,
  merged_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS indexer_seen (
  instance TEXT NOT NULL,
  ext_id INTEGER NOT NULL,
  name TEXT NOT NULL,
  PRIMARY KEY(instance, ext_id)
);
CREATE TABLE IF NOT EXISTS indexer_status (
  instance TEXT NOT NULL,
  name TEXT NOT NULL,
  state TEXT NOT NULL,
  last_active TEXT,
  PRIMARY KEY(instance, name)
);
CREATE TABLE IF NOT EXISTS indexer_hint (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  instance TEXT NOT NULL,
  ext_id INTEGER NOT NULL,
  old_name TEXT NOT NULL,
  new_name TEXT NOT NULL,
  noticed_at TEXT NOT NULL,
  dismissed INTEGER NOT NULL DEFAULT 0,
  UNIQUE(instance, ext_id, old_name, new_name)
);
CREATE TABLE IF NOT EXISTS indexer_prefs (
  name TEXT PRIMARY KEY,
  paid REAL,
  months REAL,
  lifetime INTEGER NOT NULL DEFAULT 0,
  ends TEXT,
  daily_limit INTEGER
);
CREATE TABLE IF NOT EXISTS probe_lineup (
  probe_id INTEGER NOT NULL REFERENCES probes(id),
  instance TEXT NOT NULL,
  name TEXT NOT NULL,
  state TEXT NOT NULL,
  returned_at TEXT,
  PRIMARY KEY(probe_id, name)
);
CREATE TABLE IF NOT EXISTS indexer_retired (
  name TEXT PRIMARY KEY,
  confirmed_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_lineup_name ON probe_lineup(instance, name);
CREATE INDEX IF NOT EXISTS ix_grabs_inst ON grabs(source, instance, download_id);
CREATE INDEX IF NOT EXISTS ix_grabs_when ON grabs(grabbed_at);
CREATE INDEX IF NOT EXISTS ix_probes_grab ON probes(grab_id);
"""

_conn = None
_lock = threading.RLock()

class DatabaseUnreadable(RuntimeError):
    """The database file exists but could not be read (disk full, permissions, damage...). IndexWatch stops instead of
    touching the file: a read error says nothing about what is in it, and moving it aside would hide good data."""

def _set_aside_old(path):
    """A database from before slot-based instances is renamed (never deleted) so a fresh one can start.
    The -wal/-shm files move with it: leaving them behind would attach stale data to the new database.
    This happens ONLY when the file is read successfully and positively has the old layout. Any error reading it
    raises DatabaseUnreadable and leaves every file exactly where it is."""
    if not os.path.exists(path):
        return None
    try:
        c = sqlite3.connect(path)
        try:
            tables = {r[0] for r in c.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            if "grabs" in tables and "instances" not in tables:
                c.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        finally:
            c.close()
    except sqlite3.Error as e:
        raise DatabaseUnreadable(
            f"cannot read {path}: {e}. The file was NOT changed or moved. Check free disk space on the Docker host, "
            f"the folder's permissions (the app runs as user 1000) and that /data is the right folder, then restart.") from e
    if "instances" in tables or "grabs" not in tables:
        return None                   # current layout, or an empty file: use it as is
    dest = f"{path}.old-{time.strftime('%Y%m%d-%H%M%S', time.gmtime())}"
    for suffix in ("", "-wal", "-shm"):
        if os.path.exists(path + suffix):
            os.replace(path + suffix, dest + suffix)
    return dest

SCHEMA_VERSION = 9

def _migrate(c):
    """Bring an older database up to date in place. Add a step here for every future schema change."""
    cols = {r[1] for r in c.execute("PRAGMA table_info(instances)")}
    for col, ddl in (("url", "TEXT NOT NULL DEFAULT ''"), ("api_key", "TEXT NOT NULL DEFAULT ''"),
                     ("enabled", "INTEGER NOT NULL DEFAULT 1"), ("removed", "INTEGER NOT NULL DEFAULT 0")):
        if col not in cols:
            c.execute(f"ALTER TABLE instances ADD COLUMN {col} {ddl}")
    gcols = {r[1] for r in c.execute("PRAGMA table_info(grabs)")}
    if "excluded" not in gcols:
        c.execute("ALTER TABLE grabs ADD COLUMN excluded INTEGER NOT NULL DEFAULT 0")      # grabs the owner left out of the statistics
    if gcols and "quality_profile" not in gcols:
        c.execute("ALTER TABLE grabs ADD COLUMN quality_profile TEXT")    # 8: the quality profile's name, recorded from history sync
    # Grabs from before this version keep no profile: the only one Radarr/Sonarr can tell now is today's, which may not be
    # the one used then. Grabs from here on get it filled in when history sync sees them.
    if c.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='kv'").fetchone():
        c.execute("INSERT OR IGNORE INTO kv(k,v) VALUES('quality_profile_since',?)", (time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),))
    # 9: an incomplete check the owner marked as reviewed (when); it still counts, the flag just stops asking for attention
    pcols = {r[1] for r in c.execute("PRAGMA table_info(probes)")}
    if pcols and "flag_reviewed" not in pcols:
        c.execute("ALTER TABLE probes ADD COLUMN flag_reviewed TEXT")
    # 9: the custom format names Radarr/Sonarr matched (a JSON list), for the grab and for each search result.
    # NULL = not recorded (older rows); "[]" = recorded, none matched.
    for table in ("grabs", "candidates"):
        tcols = {r[1] for r in c.execute(f"PRAGMA table_info({table})")}
        if tcols and "cf_names" not in tcols:
            c.execute(f"ALTER TABLE {table} ADD COLUMN cf_names TEXT")
    cols = {r[1] for r in c.execute("PRAGMA table_info(probes)")}
    for col in ("rerun_requested", "rerun_at", "rerun_error"):              # "Run check again" on the grab page
        if cols and col not in cols:                       # (SCHEMA has already created the table on a real start)
            c.execute(f"ALTER TABLE probes ADD COLUMN {col} TEXT")
    # 7: indexer_prefs (price, lifetime, daily check limit) and probe_lineup (the indexer list at each check) are new tables,
    # created by SCHEMA above. Nothing existing is changed.
    # 8: indexer_retired (removals the owner confirmed on the Indexers page) is a new table, created by SCHEMA above.
    # 8: an indexer that returned results in a check was not failing in it, whatever Radarr/Sonarr's health message said
    # (0.7.0 flagged it anyway). Clear those marks once; new checks never set them.
    if {r[0] for r in c.execute("SELECT name FROM sqlite_master WHERE type='table' AND name IN ('probe_lineup','candidates')")} == {"probe_lineup", "candidates"}:
        c.execute("UPDATE probe_lineup SET state='active' WHERE state='failing' AND EXISTS "
                  "(SELECT 1 FROM candidates c WHERE c.probe_id=probe_lineup.probe_id AND c.indexer=probe_lineup.name)")
    c.execute("INSERT INTO settings(k,v) VALUES('schema_version',?) ON CONFLICT(k) DO UPDATE SET v=excluded.v",
              (str(SCHEMA_VERSION),))
    c.commit()

def init():
    global _conn
    os.makedirs(cfg.DATA_DIR, exist_ok=True)
    path = os.path.join(cfg.DATA_DIR, "indexwatch.db")
    old = _set_aside_old(path)
    _conn = sqlite3.connect(path, check_same_thread=False)
    _conn.row_factory = sqlite3.Row
    _conn.execute("PRAGMA journal_mode=WAL")
    _conn.executescript(SCHEMA)
    _migrate(_conn)
    _conn.execute("UPDATE probes SET status='scheduled' WHERE status='running'")
    _conn.commit()
    if old:
        log.warning("previous database set aside as %s and a fresh one started", os.path.basename(old))

def checkpoint():
    """Fold the write-ahead log into the main file, so a plain copy of indexwatch.db is complete."""
    try:
        with _lock:
            _conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    except Exception:
        pass

def run(sql, params=()):
    with _lock:
        cur = _conn.execute(sql, params)
        _conn.commit()
        return cur

def rows(sql, params=()):
    with _lock:
        return [dict(r) for r in _conn.execute(sql, params).fetchall()]

def row(sql, params=()):
    r = rows(sql, params)
    return r[0] if r else None
