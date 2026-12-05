import os, re

def _dur(s):
    s = s.strip().lower()
    return int(float(s[:-1]) * {"s": 1, "m": 60, "h": 3600, "d": 86400}[s[-1]])

def _label(s):
    return re.sub(r"\s+", " ", s or "").strip()[:60]

def env_instances():
    """RADARR_* / RADARR2_* / RADARR3_* / RADARR4_* (same for SONARR). An instance is enabled by its API key.
    The SLOT (radarr, radarr2, ... sonarr4) is the instance's permanent identity: history is stored against it and
    webhook URLs use it. NAME is only a display label, any text, and can be changed at any time."""
    out = []
    for app, default_url in (("radarr", "http://radarr:7878"), ("sonarr", "http://sonarr:8989")):
        for n in ("", "2", "3", "4"):
            pre = f"{app.upper()}{n}"
            key = os.environ.get(f"{pre}_API_KEY", "").strip()
            if not key:
                continue
            url = os.environ.get(f"{pre}_URL", "").strip() or (default_url if n == "" else "")
            if not url:
                continue
            slot = f"{app}{n}"
            out.append({"app": app, "slot": slot, "name": _label(os.environ.get(f"{pre}_NAME", "")) or slot,
                        "url": url, "key": key})
    return out

# Since the settings moved into the database, the environment is only read ONCE: on the first start, to import an existing
# setup (see settings.bootstrap_from_env). After that the values below are overwritten at startup by settings.apply().
WEBHOOK_TOKEN = os.environ.get("WEBHOOK_TOKEN", "")
DATA_DIR = os.environ.get("DATA_DIR", "/data")
# Public demo: fake data, read-only, no login, no outside connections. Meant only for a separate public deployment.
DEMO = os.environ.get("DEMO_MODE", "").strip().lower() in ("1", "true", "yes", "on")
# The version number is baked into the published image (see the Dockerfile). A local build has none ("dev"), so it never checks for updates.
VERSION = (os.environ.get("INDEXWATCH_VERSION", "") or "dev").strip().lstrip("v")
# The release this source is (or is about to become). Bump it together with the CHANGELOG heading at every release
# (tests/test_version.py checks that the two match). Only shown on builds without a tag, as "0.7.0 (dev build)".
RELEASE = "0.8.0"

def display_version():
    """What the footer shows: the tag of a published image, or the source's release number marked as a dev build."""
    return VERSION if re.fullmatch(r"\d+\.\d+\.\d+", VERSION) else f"{RELEASE} (dev build)"
UPDATE_CHECK = os.environ.get("UPDATE_CHECK", "1").strip().lower() not in ("0", "false", "no", "off")
DEMO_RESET_HOURS = float(os.environ.get("DEMO_RESET_HOURS", "12") or 12)
OFFSETS = [(o.strip(), _dur(o)) for o in os.environ.get("PROBE_OFFSETS", "5m,24h").split(",") if o.strip()]
SYNC_MINUTES = float(os.environ.get("SYNC_MINUTES", "5"))
SYNC_LOOKBACK_DAYS = int(os.environ.get("SYNC_LOOKBACK_DAYS", "14"))
BACKFILL_DAYS = int(os.environ.get("BACKFILL_DAYS", "90"))
PROBE_GRACE_MIN = int(os.environ.get("PROBE_GRACE_MIN", "15"))
MIN_SAMPLE = int(os.environ.get("MIN_SAMPLE", "30"))
MIN_DECISIVE = int(os.environ.get("MIN_DECISIVE", "1"))     # decisive grabs needed for Keep; fewer (but some) is Marginal
# Rejections that describe the state of YOUR library, not the release or indexer.
# Candidates rejected only for these reasons still count as eligible.
IGNORABLE = [s.strip().lower() for s in os.environ.get(
    "IGNORABLE_REJECTIONS",
    "in queue,existing file,equal or higher,meets cutoff,cutoff,not an upgrade,upgrade,already imported,already downloaded",
).split(",") if s.strip()]

# setting key -> (environment variable, default text). The database stores these as text.
SETTING_ENV = {
    "probe_offsets": ("PROBE_OFFSETS", "5m,24h"),
    "sync_minutes": ("SYNC_MINUTES", "5"),
    "backfill_days": ("BACKFILL_DAYS", "90"),
    "min_sample": ("MIN_SAMPLE", "30"),
    "min_decisive": ("MIN_DECISIVE", "1"),
    "ignorable_rejections": ("IGNORABLE_REJECTIONS",
        "in queue,existing file,equal or higher,meets cutoff,cutoff,not an upgrade,upgrade,already imported,already downloaded"),
    "tz": ("TZ", "UTC"),
    "update_check": ("UPDATE_CHECK", "1"),
}
