"""Public demo mode (DEMO_MODE=1): sample data, read-only, no login, no outside connections.

It is meant for a separate public deployment and for nothing else. Safety rules, all enforced in code and tests:
- it only ever uses a database it created itself (marked "demo_database"). Anything else in the data folder makes it
  refuse to start, so setting the flag on a real installation can never touch or expose real data;
- it refuses to start if Radarr/Sonarr credentials are in the environment;
- it never creates a Radarr/Sonarr client, never runs the worker, and the connection test is switched off;
- every request that is not a plain GET/HEAD is refused (see main.py), and webhooks, setup, login and exports are closed.
All names, titles and numbers are invented."""
import json, logging, os, random, secrets, shutil, sqlite3, tempfile, threading
from datetime import timedelta
from . import config as cfg, db, store, worker

log = logging.getLogger("indexwatch")
MARKER = "demo_database"

class DemoRefused(RuntimeError):
    """Demo mode will not start here (it would be next to real data or credentials)."""

def prepare():
    """Run before the database is opened. Removes a previous DEMO database; refuses anything else."""
    if cfg.env_instances():
        raise DemoRefused("DEMO_MODE is on, but Radarr/Sonarr credentials (RADARR_API_KEY / SONARR_API_KEY ...) are set in the "
                          "environment. Demo mode must never run next to real credentials. Nothing was changed.")
    path = os.path.join(cfg.DATA_DIR, "indexwatch.db")
    if not os.path.exists(path):
        return
    if os.path.getsize(path) > 0:
        # Look at a COPY, so the original is never opened (opening a write-ahead-log database, even read-only, can leave
        # extra files behind). The -wal file is copied too, because a marker written recently may only be in there.
        try:
            with tempfile.TemporaryDirectory() as tmp:
                shutil.copyfile(path, os.path.join(tmp, "copy.db"))
                if os.path.exists(path + "-wal"):
                    shutil.copyfile(path + "-wal", os.path.join(tmp, "copy.db-wal"))
                c = sqlite3.connect(os.path.join(tmp, "copy.db"))
                try:
                    mark = c.execute("SELECT v FROM kv WHERE k=?", (MARKER,)).fetchone()
                finally:
                    c.close()
        except (sqlite3.Error, OSError) as e:
            raise DemoRefused(f"DEMO_MODE is on, but {path} could not be read as a demo database ({e}). It was NOT changed "
                              f"or deleted. Point DATA_DIR at an empty folder.") from e
        if not mark:
            raise DemoRefused(f"DEMO_MODE is on, but {path} is a real IndexWatch database, not a demo one. It was NOT changed "
                              f"or deleted. Never run demo mode on real data: point DATA_DIR at an empty folder.")
    for suffix in ("", "-wal", "-shm"):      # only a demo database (or an empty file) gets here
        try:
            os.remove(path + suffix)
        except FileNotFoundError:
            pass

# ---- invented content
INDEXERS = ["Lighthouse NZB", "Copperfield Index", "Nightjar Usenet", "Harborline", "Quillmark", "Saltmarsh Index"]
INSTANCES = (("radarr", "radarr", "Radarr (Movies)"), ("radarr2", "radarr", "Radarr (4K)"),
             ("sonarr", "sonarr", "Sonarr (TV)"), ("sonarr2", "sonarr", "Sonarr (Anime)"))
FILMS = ["The Glass Orchard", "Midnight at Kestrel Bay", "Paper Lanterns", "A Quiet Frequency", "Ironwood Station", "The Cartographer's Daughter",
         "Salt and Static", "Northbound Light", "Hollow Summer", "The Last Beacon Keeper", "Velvet Hours", "Ember Road"]
SHOWS = ["Tidewater Court", "Ashgrove Mysteries", "Night Shift Diaries", "Kestrel County", "Signal Fire", "Copper Valley",
         "The Small Hours", "Harbor Street", "Winterfell Row", "Lowland"]
QUALITIES = (("WEBDL-2160p", 20, "2160p.WEB-DL.DDP5.1.H265", (14, 38)), ("WEBDL-1080p", 15, "1080p.WEB-DL.DDP5.1.H264", (2, 11)),
             ("HDTV-720p", 10, "720p.HDTV.x264", (1, 4)))
GB = 1_000_000_000
# (indexer, total paid, months it covers, lifetime, ends soon): the Cost column, a Lifetime indexer and an "ends in 18 days" note
PRICES = (("Lighthouse NZB", 20, 12, 0, False), ("Copperfield Index", 15, 6, 0, False), ("Nightjar Usenet", 60, None, 1, False),
          ("Harborline", 12, 12, 0, True), ("Quillmark", 10, 3, 0, False), ("Saltmarsh Index", 24, 12, 0, False))
# saved views on the Grabs page (the query in the order main.VIEW_KEYS keeps)
VIEWS = [{"id": 1, "name": "Failed downloads", "q": "outcome=failed"},
         {"id": 2, "name": "Checks still to run", "q": "checks=scheduled"},
         {"id": 3, "name": "Lighthouse NZB imports", "q": "outcome=imported&indexer=Lighthouse+NZB"}]

def _ts(t):
    return store.iso(t)

def seed():
    """(Re)build the sample data in one transaction. Dates are relative to now, so the data always looks current."""
    rnd = random.Random(7)
    now = store.now()
    with db._lock:
        c = db._conn
        try:
            for t in ("candidates", "probes", "grabs", "instances", "settings", "indexer_prefs"):
                c.execute(f"DELETE FROM {t}")
            c.execute("INSERT INTO kv(k,v) VALUES(?,?) ON CONFLICT(k) DO UPDATE SET v=excluded.v", (MARKER, "1"))
            put = lambda k, v: c.execute("INSERT INTO settings(k,v) VALUES(?,?) ON CONFLICT(k) DO UPDATE SET v=excluded.v", (k, str(v)))
            for key, (_var, default) in cfg.SETTING_ENV.items():
                put(key, default)                       # defaults only: the environment is never read in demo mode
            put("env_imported", "1"); put("tz_chosen", "1"); put("webhook_token", secrets.token_urlsafe(16))
            # pricing is on in the demo, so the Cost column and the Pricing tab show what they do (all prices invented)
            put("pricing_on", "1"); put("currency", "$")
            ends = (now.astimezone(store.TZ) + timedelta(days=18)).date().isoformat()
            for name, paid, months, lifetime, end in PRICES:
                c.execute("INSERT INTO indexer_prefs(name,paid,months,lifetime,ends) VALUES(?,?,?,?,?)",
                          (name, paid, months, lifetime, ends if end else None))
            put("grab_views", json.dumps(VIEWS))
            for slot, app, name in INSTANCES:
                c.execute("INSERT INTO instances(slot,app,name,url,api_key,enabled,removed) VALUES(?,?,?,?,?,1,0)",
                          (slot, app, name, f"http://{slot}.example.invalid:7878", "demo-not-a-real-key"))

            def add_grab(mins, slot, title, relname, ix, q, size, cf, outcome, kind="single", mid=None):
                t = now - timedelta(minutes=mins)
                done_at = t + timedelta(hours=2)
                if outcome != "pending" and done_at > now:
                    outcome = "pending"
                app = "radarr" if slot.startswith("radarr") else "sonarr"
                add_grab.n += 1
                fmts = (["Preferred group"] if cf >= 25 else []) + (["Atmos"] if cf >= 35 else [])
                cur = c.execute("INSERT INTO grabs(source,instance,media_id,media_title,download_id,release_title,indexer,size,quality,cf_score,"
                                "grabbed_at,outcome,outcome_at,kind,cf_names) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                                (app, slot, mid or add_grab.n, title, f"DEMO{add_grab.n}", relname, ix, size, q, cf, _ts(t), outcome,
                                 _ts(done_at) if outcome != "pending" else None, kind, json.dumps(fmts)))
                return cur.lastrowid, t
            add_grab.n = 0

            def add_probe(gid, label, due, cands=None, error=None):
                status = "error" if error else ("done" if due <= now else "scheduled")
                cur = c.execute("INSERT INTO probes(grab_id,label,due_at,ran_at,status,attempts,error) VALUES(?,?,?,?,?,?,?)",
                                (gid, label, _ts(due), _ts(due) if status in ("done", "error") else None, status, 0 if status == "scheduled" else 1, error))
                if status != "done":
                    return
                for k in cands or []:
                    c.execute("INSERT INTO candidates(probe_id,guid,indexer,title,quality,quality_weight,cf_score,size,age_hours,rejections,is_pack,cf_names) "
                              "VALUES(?,?,?,?,?,?,?,?,?,?,0,?)",
                              (cur.lastrowid, f"{k['ix']}-{k['title']}", k["ix"], k["title"], k["q"], k["qw"], k["cf"], k["size"],
                               round(rnd.uniform(1, 400), 1), json.dumps(k.get("rej", [])), json.dumps(k.get("fmt", []))))

            def cands_for(base, winner, tie=None, rejected=False, size=18 * GB, beaten=None):
                web = dict(title=base + ".2160p.WEB-DL.DDP5.1.Atmos.H265-NORTH", q="WEBDL-2160p", qw=20, cf=35, size=size,
                           fmt=["Preferred group", "Atmos"])
                if beaten:
                    # a later check where another indexer found something better: the earlier winner still offers its release
                    out = [dict(ix=winner, title=base + ".2160p.BluRay.REMUX.TrueHD.Atmos-VAULT", q="Remux-2160p", qw=21, cf=40, size=size * 2,
                                fmt=["Remux", "Atmos"]),
                           dict(web, ix=beaten)]
                else:
                    out = [dict(web, ix=winner)]
                if tie:
                    out.append(dict(web, ix=tie))
                for ix in rnd.sample([i for i in INDEXERS if i not in (winner, tie, beaten)], 2):
                    out.append(dict(ix=ix, title=base + ".1080p.WEB-DL.DDP5.1.H264-TIDE", q="WEBDL-1080p", qw=15, cf=0, size=size // 3))
                if rejected:
                    out.append(dict(ix=INDEXERS[3], title=base + ".720p.HDTV.x264-DRIFT", q="HDTV-720p", qw=10, cf=-15, size=size // 8,
                                    rej=["Release in queue already", "Quality cutoff not met"], fmt=["Unwanted group"]))
                return out

            # who tends to win: the first indexers carry most grabs, the last ones rarely matter
            weights = [INDEXERS[0]] * 6 + [INDEXERS[1]] * 4 + [INDEXERS[2]] * 3 + [INDEXERS[3]] * 2 + [INDEXERS[4]] + [INDEXERS[5]]
            n_grabs = 170
            for i in range(n_grabs):
                slot = rnd.choice([s for s, _a, _n in INSTANCES])
                film = slot.startswith("radarr")
                title = rnd.choice(FILMS) + f" ({rnd.randint(2008, 2025)})" if film else \
                    rnd.choice(SHOWS) + " S0%dE%02d" % (rnd.randint(1, 4), rnd.randint(1, 12))
                ix = rnd.choice(weights)
                q = rnd.choice(QUALITIES)
                size = int(rnd.uniform(*q[3]) * GB)
                base = title.replace(" ", ".").replace("(", "").replace(")", "").replace("'", "")
                outcome = rnd.choices(["imported", "failed", "pending"], [82, 12, 6])[0]
                mins = 45 + i * (60 * 24 * 75) // n_grabs
                gid, t = add_grab(mins, slot, title, base + "." + q[2] + "-GRP", ix, q[0], size, rnd.choice([0, 10, 15, 25, 35, 40]), outcome)
                tie = rnd.choice(INDEXERS) if rnd.random() < .35 else None
                win = ix
                if ix == INDEXERS[5]:
                    # the last indexer only ever offers what another one offers as well: the story of a "Drop candidate"
                    win, tie = INDEXERS[0], INDEXERS[5]
                elif ix == INDEXERS[4]:
                    # a second Drop candidate. Sometimes only these two have the release, so dropping both together loses it
                    # (what the Redundancy page is for)
                    win, tie = (INDEXERS[5], INDEXERS[4]) if rnd.random() < .5 else (INDEXERS[1], INDEXERS[4])
                elif tie == ix or tie in (INDEXERS[4], INDEXERS[5]):
                    tie = None
                add_probe(gid, "5m", t + timedelta(minutes=5), cands_for(base, win, tie, size=size))
                if rnd.random() < .8 or win == INDEXERS[1]:
                    add_probe(gid, "24h", t + timedelta(hours=24), cands_for(base, win, tie, size=size))
                else:
                    # fast, not unique: by the final check another indexer has something better
                    add_probe(gid, "24h", t + timedelta(hours=24), cands_for(base, INDEXERS[1], None if tie == INDEXERS[1] else tie, size=size, beaten=win))

            # a few rows that show what the Grabs pages can look like
            LONG = "Archive Series 08 (2024) S04E12 Extended Director Cut 2160p Remux Dual Audio Multi Subs Complete Season Edition Special"
            gid, t = add_grab(12, "sonarr", LONG, LONG.replace(" ", ".") + "-ZENITH", INDEXERS[1], "Remux-2160p", 52 * GB, 40, "pending")
            add_probe(gid, "5m", t + timedelta(minutes=5), cands_for(LONG.replace(" ", "."), INDEXERS[1], size=52 * GB))
            add_probe(gid, "24h", t + timedelta(hours=24))
            for k, (ix, cf, oc, bad5) in enumerate([(INDEXERS[3], -15, "failed", True), (INDEXERS[4], 0, "failed", False), (INDEXERS[0], 15, "imported", False)]):
                gid, t = add_grab(60 * 30 + k * 20, "sonarr", "Tidewater Court S02E07", "Tidewater.Court.S02E07.1080p.WEB-DL-G%d" % k, ix,
                                  "WEBDL-1080p", 4 * GB, cf, oc, mid=9999)
                add_probe(gid, "5m", t + timedelta(minutes=5), None if bad5 else cands_for("Tidewater.Court.S02E07", ix, None, True, 4 * GB),
                          "the instance did not answer in time" if bad5 else None)
                add_probe(gid, "24h", t + timedelta(hours=24), cands_for("Tidewater.Court.S02E07", ix, INDEXERS[1] if k == 2 else None, True, 4 * GB))
            add_grab(60 * 20, "sonarr2", "Ashgrove Mysteries S01 Season Pack", "Ashgrove.Mysteries.S01.1080p.BluRay-HAVEN", INDEXERS[2],
                     "Bluray-1080p", 40 * GB, 25, "imported", kind="pack")

            # Older history, from 76 days to about 14 months back, so the longer windows and "All time" tell their own story:
            # Harborline used to win a lot more often than it does now. A few grabs were removed from the queue by hand,
            # and two are excluded from the statistics.
            old = [INDEXERS[3]] * 5 + [INDEXERS[0]] * 4 + [INDEXERS[1]] * 3 + [INDEXERS[2]] * 2 + [INDEXERS[4], INDEXERS[5]]
            n_old = 140
            for i in range(n_old):
                slot = rnd.choice([s for s, _a, _n in INSTANCES])
                film = slot.startswith("radarr")
                title = rnd.choice(FILMS) + f" ({rnd.randint(2008, 2025)})" if film else \
                    rnd.choice(SHOWS) + " S0%dE%02d" % (rnd.randint(1, 4), rnd.randint(1, 12))
                ix = rnd.choice(old)
                q = rnd.choice(QUALITIES)
                size = int(rnd.uniform(*q[3]) * GB)
                base = title.replace(" ", ".").replace("(", "").replace(")", "").replace("'", "")
                outcome = rnd.choices(["imported", "failed", "removed"], [84, 11, 5])[0]
                mins = 60 * 24 * 76 + i * (60 * 24 * 350) // n_old
                gid, t = add_grab(mins, slot, title, base + "." + q[2] + "-GRP", ix, q[0], size, rnd.choice([0, 10, 15, 25, 35, 40]), outcome)
                win, tie = ix, (rnd.choice(INDEXERS) if rnd.random() < .3 else None)
                if ix in (INDEXERS[4], INDEXERS[5]):
                    win, tie = INDEXERS[3], ix       # the Drop candidates only ever tie
                elif tie in (ix, INDEXERS[4], INDEXERS[5]):
                    tie = None
                add_probe(gid, "5m", t + timedelta(minutes=5), cands_for(base, win, tie, size=size))
                add_probe(gid, "24h", t + timedelta(hours=24), cands_for(base, win, tie, size=size))
                if i in (20, 90):
                    c.execute("UPDATE grabs SET excluded=1 WHERE id=?", (gid,))
            c.commit()
        except Exception:
            c.rollback()
            raise
    at = store.iso(store.now())
    for slot, _app, _name in INSTANCES:
        worker.STATUS[slot] = {"ok": True, "at": at, "error": ""}
    log.info("demo data created: %d instances, %d grabs", len(INSTANCES), add_grab.n)

def _reset_loop():
    wait = max(1.0, cfg.DEMO_RESET_HOURS * 3600)
    while not worker.stop.wait(wait):
        try:
            seed()
        except Exception:
            log.exception("demo reset failed")

def start_reset():
    """Rebuild the sample data every DEMO_RESET_HOURS (default 12), so the dates never go stale."""
    threading.Thread(target=_reset_loop, daemon=True, name="demo-reset").start()
