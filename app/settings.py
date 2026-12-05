"""Settings and instances live in the database. The environment is read exactly once, on the first start, to import an
existing setup; after that the database is the only source of truth."""
import logging, os, re, secrets
from zoneinfo import ZoneInfo
from . import arr, config as cfg, db, store

log = logging.getLogger("indexwatch")

def get(k, default=None):
    r = db.row("SELECT v FROM settings WHERE k=?", (k,))
    return r["v"] if r else default

def put(k, v):
    db.run("INSERT INTO settings(k,v) VALUES(?,?) ON CONFLICT(k) DO UPDATE SET v=excluded.v", (k, str(v)))

def instances():
    """Enabled instances that have a URL and an API key: what the worker and webhooks use."""
    return [{"app": r["app"], "slot": r["slot"], "name": r["name"], "url": r["url"], "key": r["api_key"]}
            for r in db.rows("SELECT * FROM instances WHERE enabled=1 AND removed=0 AND url<>'' AND api_key<>'' ORDER BY slot")]

def bootstrap_from_env():
    """First start only: copy an existing environment-variable setup into the database. Returns a short summary or None."""
    if get("env_imported"):
        return None
    env_inst = cfg.env_instances()
    for i in env_inst:
        db.run("INSERT INTO instances(slot,app,name,url,api_key,enabled) VALUES(?,?,?,?,?,1) "
               "ON CONFLICT(slot) DO UPDATE SET app=excluded.app, name=excluded.name, url=excluded.url, "
               "api_key=excluded.api_key, enabled=1, removed=0", (i["slot"], i["app"], i["name"], i["url"], i["key"]))
    for key, (var, default) in cfg.SETTING_ENV.items():
        put(key, os.environ.get(var, default))
    # An existing setup keeps its token exactly as it was, so webhooks already configured in Radarr/Sonarr keep working.
    # A brand-new install gets a random one.
    token = os.environ.get("WEBHOOK_TOKEN", "") if env_inst else secrets.token_urlsafe(16)
    put("webhook_token", token)
    put("env_imported", "1")
    return f"imported {len(env_inst)} instance(s) and the settings from the environment"

def apply():
    """Load the stored settings into the running configuration. Safe to call again after a change."""
    def num(key, cast, fallback):
        try:
            return cast(get(key, cfg.SETTING_ENV[key][1]))
        except (TypeError, ValueError):
            log.warning("setting %s has an invalid value; using %s", key, fallback)
            return fallback
    try:
        offs = [(o.strip(), cfg._dur(o)) for o in get("probe_offsets", "5m,24h").split(",") if o.strip()]
    except (KeyError, ValueError):
        offs = []
    if offs:
        cfg.OFFSETS = offs
    else:
        log.warning("setting probe_offsets is invalid; keeping the previous check times")
    cfg.SYNC_MINUTES = num("sync_minutes", float, cfg.SYNC_MINUTES)
    cfg.BACKFILL_DAYS = num("backfill_days", int, cfg.BACKFILL_DAYS)
    cfg.MIN_SAMPLE = num("min_sample", int, cfg.MIN_SAMPLE)
    cfg.MIN_DECISIVE = num("min_decisive", int, cfg.MIN_DECISIVE)
    cfg.IGNORABLE = [s.strip().lower() for s in (get("ignorable_rejections", "") or "").split(",") if s.strip()]
    cfg.WEBHOOK_TOKEN = get("webhook_token", "") or ""
    store.set_tz(get("tz", "UTC"))
    store.set_clock(get("time_format", "24h"))
    cfg.UPDATE_CHECK = (get("update_check", "1") or "").strip().lower() not in ("0", "false", "no", "off", "")


# ---------------------------------------------------------------------------------------------------------------------
# Editing settings from the browser
# ---------------------------------------------------------------------------------------------------------------------
START_PAGES = {"indexers": "/indexers", "grabs": "/grabs", "redundancy": "/redundancy"}   # Settings, Display: the page "/" opens

TUNING = ("probe_offsets", "sync_minutes", "backfill_days", "min_sample", "min_decisive", "ignorable_rejections")
_DUR = re.compile(r"^(\d+(?:\.\d+)?)([smhd])$")

def _split_offsets(offs):
    """Stored check times -> the two the verdicts use. A single time is the final check. Anything in between is returned as
    `extra_checks`: older versions allowed up to four, and those still run, but only the first and the last count."""
    return {"early_check": offs[0] if len(offs) > 1 else "", "final_check": offs[-1] if offs else "",
            "extra_checks": offs[1:-1]}

def norm_offsets(text):
    return ",".join(x.strip().lower() for x in (text or "").split(",") if x.strip())

def current():
    """Stored values as the form shows them."""
    d = {k: get(k, cfg.SETTING_ENV[k][1]) for k in cfg.SETTING_ENV}
    offs = [x.strip() for x in d["probe_offsets"].split(",") if x.strip()]
    d["probe_offsets"] = ", ".join(offs)
    d.update(_split_offsets(offs))
    d["ignorable_rejections"] = "\n".join(x.strip() for x in d["ignorable_rejections"].split(",") if x.strip())
    d["public_url"] = get("public_url", "")
    d["time_format"] = "12h" if get("time_format", "24h") == "12h" else "24h"
    d["start_page"] = get("start_page", "indexers") if get("start_page", "indexers") in START_PAGES else "indexers"
    d["update_check"] = "0" if (d["update_check"] or "").strip().lower() in ("0", "false", "no", "off", "") else "1"
    return d

def defaults():
    d = {k: v[1] for k, v in cfg.SETTING_ENV.items() if k in TUNING}
    d["probe_offsets"] = ", ".join(d["probe_offsets"].split(","))
    d.update(_split_offsets([x.strip() for x in d["probe_offsets"].split(",") if x.strip()]))
    d["ignorable_rejections"] = "\n".join(d["ignorable_rejections"].split(","))
    return d

def validate(f):
    """f: raw form values. Returns (clean values as stored, {field: message}). Nothing is saved here."""
    out, err = {}, {}
    # check times: the form has an early and a final field; callers that send one list (probe_offsets) still work
    def secs_of(x):
        m = _DUR.match(x)
        return float(m.group(1)) * {"s": 1, "m": 60, "h": 3600, "d": 86400}[m.group(2)] if m else None
    if "final_check" in f or "early_check" in f:
        early, final = (f.get("early_check") or "").strip().lower(), (f.get("final_check") or "").strip().lower()
        for key, x, label in (("early_check", early, "early"), ("final_check", final, "final")):
            if not x:
                if key == "final_check":
                    err[key] = "Enter the final check time, for example 24h."
            elif secs_of(x) is None:
                err[key] = "Use a number and a unit (m = minutes, h = hours, d = days), for example 5m or 24h."
            elif not 60 <= secs_of(x) <= 30 * 86400:
                err[key] = f"The {label} check must be between 1 minute and 30 days."
        if not err and early and secs_of(early) >= secs_of(final):
            err["early_check"] = "The early check must be shorter than the final check."
        if not err:
            out["probe_offsets"] = ",".join(x for x in (early, final) if x)
    else:
        parts = [x.strip().lower() for x in re.split(r"[,\s]+", f.get("probe_offsets", "")) if x.strip()]
        secs = [secs_of(x) for x in parts]
        if not parts:
            err["probe_offsets"] = "Enter at least one check time, for example 5m, 24h."
        elif any(v is None for v in secs):
            err["probe_offsets"] = "Use a number and a unit (m = minutes, h = hours, d = days), separated by commas, for example 5m, 24h."
        elif len(parts) > 4:
            err["probe_offsets"] = "Use at most four check times."
        elif any(v < 60 or v > 30 * 86400 for v in secs):
            err["probe_offsets"] = "Each check time must be between 1 minute and 30 days."
        elif any(b <= a for a, b in zip(secs, secs[1:])):
            err["probe_offsets"] = "List the check times from shortest to longest, without repeats."
        else:
            out["probe_offsets"] = ",".join(parts)
    # numbers
    def number(key, cast, lo, hi, label):
        try:
            v = cast((f.get(key) or "").strip())
            if not lo <= v <= hi:
                raise ValueError
            out[key] = ("%g" % v) if cast is float else str(v)
        except ValueError:
            err[key] = f"{label} must be a number from {lo} to {hi}."
    number("sync_minutes", float, 1, 1440, "The sync interval")
    number("backfill_days", int, 1, 3650, "Backfill days")
    number("min_sample", int, 1, 100000, "The minimum sample")
    if "min_decisive" in f:            # added in 0.7.0: callers that do not send it leave it as stored
        number("min_decisive", int, 1, 10000, "Minimum decisive grabs for Keep")
    # ignored rejections
    items = []
    for x in re.split(r"[\n,]", f.get("ignorable_rejections", "")):
        x = x.strip().lower()
        if x and x not in items:
            items.append(x)
    if len(items) > 50 or any(len(x) > 80 for x in items):
        err["ignorable_rejections"] = "Use at most 50 phrases of up to 80 characters each."
    else:
        out["ignorable_rejections"] = ",".join(items)
    # update notice: a checkbox, so an unticked box arrives as an empty value. Only judged when the form carries it.
    if "update_check" in f:
        out["update_check"] = "1" if str(f.get("update_check") or "").strip().lower() in ("1", "on", "true", "yes") else "0"
    # time format and start page (Display): only judged when the form carries them
    if "time_format" in f:
        if f.get("time_format") in ("12h", "24h"):
            out["time_format"] = f["time_format"]
        else:
            err["time_format"] = "Choose 24-hour or 12-hour."
    if "start_page" in f:
        if f.get("start_page") in START_PAGES:
            out["start_page"] = f["start_page"]
        else:
            err["start_page"] = "Choose Indexers, Grabs or Redundancy."
    # timezone
    tz = (f.get("tz") or "").strip().lstrip(":")
    try:
        if not tz:
            raise ValueError
        ZoneInfo(tz)
        out["tz"] = tz
    except Exception:
        err["tz"] = "That is not a timezone name. Use the form Region/City, for example America/Denver or Europe/London."
    # webhook address
    u = (f.get("public_url") or "").strip().rstrip("/")
    if u and not re.match(r"^https?://[^\s/]+(/[^\s]*)?$", u, re.I):
        err["public_url"] = "Enter an address starting with http:// or https://, or leave it blank to use the one from your browser."
    else:
        out["public_url"] = u
    return out, err

def save(clean):
    for k, v in clean.items():
        put(k, v)
    apply()

def regenerate_token():
    put("webhook_token", secrets.token_urlsafe(16))
    apply()
    return cfg.WEBHOOK_TOKEN
