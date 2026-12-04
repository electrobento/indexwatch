"""Per-indexer preferences the owner types in: what the subscription cost (Settings, Experimental, Pricing) and a daily
check limit (Settings, Experimental, Check limits). Stored by indexer name, like everything else, and carried over when two names are
merged. Turning pricing off hides it everywhere but keeps what was entered."""
import re
from datetime import date, datetime
from . import db, settings, store

FIELDS = ("paid", "months", "lifetime", "ends", "daily_limit")
DAYS_PER_MONTH = 365.25 / 12

def all_prefs():
    return {r["name"]: r for r in db.rows("SELECT * FROM indexer_prefs")}

def get(name):
    return db.row("SELECT * FROM indexer_prefs WHERE name=?", (name,))

def _upsert(name, **vals):
    cur = get(name) or {"paid": None, "months": None, "lifetime": 0, "ends": None, "daily_limit": None}
    cur.update(vals)
    if cur["paid"] is None and not cur["lifetime"] and cur["daily_limit"] is None and not cur["ends"] and cur["months"] is None:
        db.run("DELETE FROM indexer_prefs WHERE name=?", (name,))      # nothing left to remember
        return
    db.run("INSERT INTO indexer_prefs(name,paid,months,lifetime,ends,daily_limit) VALUES(?,?,?,?,?,?) "
           "ON CONFLICT(name) DO UPDATE SET paid=excluded.paid, months=excluded.months, lifetime=excluded.lifetime, "
           "ends=excluded.ends, daily_limit=excluded.daily_limit",
           (name, cur["paid"], cur["months"], 1 if cur["lifetime"] else 0, cur["ends"], cur["daily_limit"]))

def save_price(name, paid, months, lifetime, ends):
    _upsert(name, paid=paid, months=None if lifetime else months, lifetime=1 if lifetime else 0, ends=ends)

def save_limit(name, n):
    _upsert(name, daily_limit=n)

def names():
    """The indexers the Settings lists offer: every name with history or listed in Radarr/Sonarr now (merged-away names
    are left out, they live on under their new name), plus any name that already has something stored."""
    from . import indexers
    aliases = indexers.alias_map()
    have = {indexers.canon(n, aliases) for n in set(indexers.data_names()) | indexers.current_names()}
    have |= set(all_prefs())
    return sorted((n for n in have if n and n not in indexers.NOT_MERGEABLE), key=str.lower)

def merge_into(c, old, new):
    """Inside indexers.merge's transaction (connection c): the surviving name keeps its own price and limit, and takes the
    old name's where it has none."""
    o = c.execute("SELECT paid,months,lifetime,ends,daily_limit FROM indexer_prefs WHERE name=?", (old,)).fetchone()
    if not o:
        return
    n = c.execute("SELECT paid,months,lifetime,ends,daily_limit FROM indexer_prefs WHERE name=?", (new,)).fetchone()
    if not n:
        c.execute("UPDATE indexer_prefs SET name=? WHERE name=?", (new, old))
        return
    o, n = dict(zip(FIELDS, o)), dict(zip(FIELDS, n))
    if n["paid"] is None and not n["lifetime"]:          # the price fields move together
        n.update(paid=o["paid"], months=o["months"], lifetime=o["lifetime"], ends=n["ends"] or o["ends"])
    if n["daily_limit"] is None:
        n["daily_limit"] = o["daily_limit"]
    c.execute("UPDATE indexer_prefs SET paid=?, months=?, lifetime=?, ends=?, daily_limit=? WHERE name=?",
              (n["paid"], n["months"], n["lifetime"], n["ends"], n["daily_limit"], new))
    c.execute("DELETE FROM indexer_prefs WHERE name=?", (old,))

# ---------------------------------------------------------------------------------------------------------------------
# Pricing
# ---------------------------------------------------------------------------------------------------------------------
def pricing_on():
    return (settings.get("pricing_on", "0") or "") == "1"

def currency():
    return settings.get("currency", "$") or "$"

def lifetime_names():
    """Indexers marked Lifetime, or nothing at all while pricing is off (then the app behaves as if it did not exist)."""
    if not pricing_on():
        return set()
    return {r["name"] for r in db.rows("SELECT name FROM indexer_prefs WHERE lifetime=1")}

def cost(pref, days, decisive, today=None):
    """What one indexer costs for the dashboard window, per decisive grab.
    Returns {"kind": none | lifetime | no_decisive | cost, "per": amount per decisive grab, "window": amount for the window,
    "ends": the end date, "days_left": days until it}. The total paid is spread evenly over the months it covers."""
    out = {"kind": "none", "per": None, "window": None, "ends": None, "days_left": None}
    if not pref:
        return out
    if pref.get("ends"):
        today = today or datetime.now(store.TZ).date()
        try:
            out["ends"] = pref["ends"]
            out["days_left"] = (date.fromisoformat(pref["ends"]) - today).days
        except ValueError:
            out["ends"] = None
    if pref.get("lifetime"):
        out["kind"] = "lifetime"
        return out
    if pref.get("paid") is None or not pref.get("months"):
        return out
    out["window"] = pref["paid"] / pref["months"] * days / DAYS_PER_MONTH
    if not decisive:
        out["kind"] = "no_decisive"
        return out
    out["kind"], out["per"] = "cost", out["window"] / decisive
    return out

def money(v):
    if v is None:
        return ""
    return f"{currency()}{v:,.2f}"

# ---------------------------------------------------------------------------------------------------------------------
# Form parsing for the two Settings lists. Both return (clean rows, {field: message}); nothing is saved here.
# ---------------------------------------------------------------------------------------------------------------------
def _rows(f):
    """Rows of a per-indexer form: fields name_<i>, paid_<i>... -> [(i, name)]."""
    out = []
    for k, v in f.items():
        m = re.fullmatch(r"name_(\d+)", k)
        if m and (v or "").strip():
            out.append((m.group(1), v.strip()))
    return sorted(out, key=lambda t: int(t[0]))

def parse_prices(f):
    clean, err = [], {}
    for i, name in _rows(f):
        paid_t, months_t = (f.get(f"paid_{i}") or "").strip(), (f.get(f"months_{i}") or "").strip()
        life = (f.get(f"life_{i}") or "") in ("1", "on", "true")
        ends_t = (f.get(f"ends_{i}") or "").strip()
        paid = months = ends = None
        paid_t = paid_t.replace(",", ".") if "," in paid_t and "." not in paid_t and len(paid_t.split(",")[-1]) <= 2 else paid_t.replace(",", "")
        if paid_t:
            try:
                paid = float(paid_t.lstrip("$€£¥"))
                if not 0 <= paid <= 1_000_000:
                    raise ValueError
            except ValueError:
                err[f"paid_{i}"] = "Enter the amount you paid, for example 24 or 24.99."
        if months_t and not life:
            try:
                months = float(months_t)
                if not 0.5 <= months <= 1200:
                    raise ValueError
            except ValueError:
                err[f"months_{i}"] = "Enter how many months it covers, from 1 to 1200."
        if paid is not None and months is None and not life and f"months_{i}" not in err:
            err[f"months_{i}"] = "How many months does that cover? Or tick Lifetime."
        if ends_t:
            try:
                if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", ends_t):
                    raise ValueError
                date.fromisoformat(ends_t)
                ends = ends_t
            except ValueError:
                err[f"ends_{i}"] = "Use the form YYYY-MM-DD, for example 2027-06-30."
        clean.append({"name": name, "paid": paid, "months": months, "lifetime": life, "ends": ends})
    cur = (f.get("currency") or "").strip()
    if len(cur) > 4:
        err["currency"] = "Use a short symbol or code, for example $, €, or EUR."
    return clean, err

def parse_limits(f):
    clean, err = [], {}
    for i, name in _rows(f):
        t = (f.get(f"limit_{i}") or "").strip()
        n = None
        if t:
            try:
                n = int(t)
                if not 1 <= n <= 100000:
                    raise ValueError
            except ValueError:
                err[f"limit_{i}"] = "Enter a whole number from 1 up, or leave it empty for no limit."
        clean.append({"name": name, "daily_limit": n})
    return clean, err
