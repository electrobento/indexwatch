"""Managing Radarr/Sonarr instances from the browser. The slot (radarr, radarr2, ...) is an instance's permanent identity:
history and webhook URLs belong to it. It is handed out once and never reused, even after the instance is removed."""
from datetime import timedelta
from . import arr, config as cfg, db, store

APPS = ("radarr", "sonarr")

def _row(slot):
    return db.row("SELECT * FROM instances WHERE slot=?", (slot,))

def mask(key):
    return ("•" * 8 + key[-4:]) if key and len(key) > 4 else ("•" * 8 if key else "")

def all_view():
    """Instances to show (removed ones are hidden but keep their history label)."""
    out = []
    for r in db.rows("SELECT * FROM instances WHERE removed=0 ORDER BY app, slot"):
        out.append({**r, "key_mask": mask(r["api_key"]), "n_grabs": db.row("SELECT count(*) n FROM grabs WHERE instance=?", (r["slot"],))["n"]})
    return out

def next_slot(app):
    """radarr, radarr2, radarr3 ... the first one that was never used (removed instances keep their slot)."""
    used = {r["slot"] for r in db.rows("SELECT slot FROM instances")}
    n = 1
    while True:
        slot = app if n == 1 else f"{app}{n}"
        if slot not in used:
            return slot
        n += 1

def validate(app, name, url, key, slot=None):
    """Returns (clean values, error text). On edit, a blank key keeps the stored one."""
    cur = _row(slot) if slot else None
    if not cur and app not in APPS:
        return None, "Choose Radarr or Sonarr."
    app = cur["app"] if cur else app
    u = arr.normalize_url(url)
    if not u:
        return None, "Enter the address starting with http:// or https://, for example http://192.168.1.10:7878."
    k = arr.clean_key(key) if (key or "").strip() else (cur["api_key"] if cur else None)
    if not k:
        return None, "Enter the API key." if not cur else "The stored API key is empty: enter it again."
    if (key or "").strip() and not arr.clean_key(key):
        return None, "The API key contains characters that are not allowed."
    label = cfg._label(name) or (slot or next_slot(app))
    dup = db.row("SELECT name FROM instances WHERE removed=0 AND app=? AND url=? AND api_key=? AND slot<>?", (app, u, k, slot or ""))
    if dup:
        return None, f"That instance is already added as “{dup['name']}”. Adding it twice would count its grabs twice."
    return {"app": app, "name": label, "url": u, "key": k}, None

def add(v):
    slot = next_slot(v["app"])
    db.run("INSERT INTO instances(slot,app,name,url,api_key,enabled,removed) VALUES(?,?,?,?,?,1,0)",
           (slot, v["app"], v["name"], v["url"], v["key"]))
    return slot

def update(slot, v):
    db.run("UPDATE instances SET name=?, url=?, api_key=? WHERE slot=?", (v["name"], v["url"], v["key"], slot))

def set_enabled(slot, on):
    db.run("UPDATE instances SET enabled=? WHERE slot=? AND removed=0", (1 if on else 0, slot))
    if on:
        # checks that fell due while it was off would be recorded hours late under a "5m" label: skip them instead
        late = store.iso(store.now() - timedelta(minutes=cfg.PROBE_GRACE_MIN))
        db.run("UPDATE probes SET status='error', error='skipped: the instance was disabled when this check was due' "
               "WHERE status='scheduled' AND due_at<? AND grab_id IN (SELECT id FROM grabs WHERE instance=?)", (late, slot))

def remove(slot):
    """Forget the connection but keep the slot and its name, so old grabs keep their label and history."""
    db.run("UPDATE instances SET enabled=0, removed=1, url='', api_key='' WHERE slot=?", (slot,))
    db.run("UPDATE probes SET status='error', error='instance removed' WHERE status='scheduled' AND grab_id IN "
           "(SELECT id FROM grabs WHERE instance=?)", (slot,))
