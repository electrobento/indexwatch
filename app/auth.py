"""One dashboard password (no username), stored as a salted scrypt hash, and a signed session cookie.
Webhooks and /health are not covered: webhooks use their own token."""
import base64, hashlib, hmac, secrets, time
from . import settings

COOKIE = "iw_session"
SESSION_DAYS = 30
MIN_LEN = 8

def hash_password(pw, salt=None):
    salt = salt or secrets.token_bytes(16)
    n, r, p = 2 ** 14, 8, 1
    h = hashlib.scrypt(pw.encode(), salt=salt, n=n, r=r, p=p, dklen=32)
    return f"scrypt${n}${r}${p}${salt.hex()}${h.hex()}"

def verify_password(pw, stored):
    try:
        _, n, r, p, salt, h = stored.split("$")
        calc = hashlib.scrypt(pw.encode(), salt=bytes.fromhex(salt), n=int(n), r=int(r), p=int(p), dklen=32)
        return hmac.compare_digest(calc.hex(), h)
    except Exception:
        return False

def has_password():
    return bool(settings.get("password_hash"))

def set_password(pw):
    """Store a new password and sign everyone out (the session signature depends on pw_version)."""
    settings.put("password_hash", hash_password(pw))
    settings.put("pw_version", secrets.token_hex(8))
    if not settings.get("session_secret"):
        settings.put("session_secret", secrets.token_hex(32))

def check_password(pw):
    h = settings.get("password_hash")
    return bool(h) and verify_password(pw, h)

def _sig(exp):
    key = (settings.get("session_secret") or "").encode()
    return hmac.new(key, f"{exp}.{settings.get('pw_version', '')}".encode(), hashlib.sha256).hexdigest()

def make_session(now=None):
    exp = int((now or time.time()) + SESSION_DAYS * 86400)
    return f"{exp}.{_sig(exp)}"

def valid_session(cookie, now=None):
    try:
        exp, sig = cookie.split(".")
        return int(exp) > (now or time.time()) and hmac.compare_digest(sig, _sig(int(exp))) and has_password()
    except Exception:
        return False

# --- slow down password guessing: after 5 wrong tries in a row, lock logins for 30s, doubling up to 15 min
_fails, _locked_until = 0, 0.0

def locked_for(now=None):
    return max(0, int(_locked_until - (now or time.time())))

def record_failure(now=None):
    global _fails, _locked_until
    _fails += 1
    if _fails >= 5:
        _locked_until = (now or time.time()) + min(30 * 2 ** (_fails - 5), 900)

def record_success():
    global _fails, _locked_until
    _fails, _locked_until = 0, 0.0

def safe_next(url):
    """Only follow a redirect target that stays on this site."""
    return url if url and url.startswith("/") and not url.startswith("//") and "\\" not in url else "/"
