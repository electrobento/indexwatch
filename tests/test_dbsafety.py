"""IndexWatch must never move or replace a database because it could not READ it (disk full, permissions, damage).
It sets a file aside only when it reads it fine and it positively has the old pre-instances layout."""
import os, sys, tempfile, sqlite3, glob, hashlib
ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
sys.path.insert(0, ROOT)
ok = []
def check(c, msg):
    ok.append(bool(c)); print(("PASS " if c else "FAIL ") + msg)
os.environ["DATA_DIR"] = tempfile.mkdtemp()
from app import db, config as cfg

def sha(p): return hashlib.sha256(open(p, "rb").read()).hexdigest()
def listing(d): return sorted(os.listdir(d))
def fresh():
    d = tempfile.mkdtemp(); cfg.DATA_DIR = d; return d, os.path.join(d, "indexwatch.db")

# 1. a file that is not a database at all: stop, touch nothing
d, p = fresh(); open(p, "wb").write(b"this is not a sqlite file" * 100); before = sha(p)
try: db.init(); raised = False
except db.DatabaseUnreadable as e: raised = True; msg = str(e)
check(raised, "an unreadable file stops startup with DatabaseUnreadable")
check(listing(d) == ["indexwatch.db"] and sha(p) == before, "unreadable file: not renamed, not changed, nothing created")
check(raised and "NOT changed" in msg and "disk space" in msg, "the error says the file was not touched and what to check")

# 2. a good, current database that hits a read error (simulated disk full): still not moved
d, p = fresh(); db.init(); db._conn.execute("INSERT INTO settings(k,v) VALUES('probe','keep')"); db._conn.commit(); db._conn.close()
before = sha(p); names = listing(d)
real = sqlite3.connect
def boom(*a, **k): raise sqlite3.OperationalError("database or disk is full")
sqlite3.connect = boom
try:
    try: db.init(); raised = False
    except db.DatabaseUnreadable: raised = True
finally:
    sqlite3.connect = real
check(raised, "a 'disk is full' read error stops startup")
check(listing(d) == names and sha(p) == before, "'disk is full': the good database is not renamed or modified")
db.init(); v = db._conn.execute("SELECT v FROM settings WHERE k='probe'").fetchone(); db._conn.close()
check(v and v[0] == "keep", "once the problem is gone the same database opens with its data")
check(not glob.glob(os.path.join(d, "*.old-*")), "no .old- file appears at any point")

# 3. an old pre-instances database is still set aside (not deleted) and its rows survive
d, p = fresh(); c = sqlite3.connect(p); c.execute("CREATE TABLE grabs(id INTEGER)"); c.execute("INSERT INTO grabs VALUES(7)"); c.commit(); c.close()
db.init(); old = glob.glob(os.path.join(d, "indexwatch.db.old-*")); db._conn.close()
check(len(old) == 1, "old-layout database is set aside as indexwatch.db.old-<date>")
check(old and sqlite3.connect(old[0]).execute("SELECT id FROM grabs").fetchone()[0] == 7, "the set-aside file keeps its data")
check(sqlite3.connect(p).execute("SELECT count(*) FROM instances").fetchone()[0] == 0, "a fresh current-layout database was started")

# 4. an empty (zero-byte) file is used as-is
d, p = fresh(); open(p, "wb").close(); db.init(); db._conn.close()
check(not glob.glob(os.path.join(d, "*.old-*")), "an empty file is used, not set aside")

# 5. a current database with data is left alone across restarts
d, p = fresh(); db.init(); db._conn.execute("INSERT INTO settings(k,v) VALUES('x','1')"); db._conn.commit(); db._conn.close()
db.init(); db._conn.close(); db.init(); v = db._conn.execute("SELECT v FROM settings WHERE k='x'").fetchone(); db._conn.close()
check(v and v[0] == "1" and not glob.glob(os.path.join(d, "*.old-*")), "restarts keep a current database and its data")

print(f"{sum(ok)}/{len(ok)} checks passed"); sys.exit(0 if all(ok) else 1)
