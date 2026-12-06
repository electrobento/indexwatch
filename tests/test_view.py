"""0.8.2: the Indexers and Redundancy pages remember the window, app and instance you picked last (per browser, in a cookie)."""
import os, re, sys, tempfile
ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
sys.path.insert(0, ROOT)
os.environ["DATA_DIR"] = tempfile.mkdtemp()
ok = []
def check(c, msg):
    ok.append(bool(c)); print(("PASS " if c else "FAIL ") + msg)
from urllib.parse import urlencode
from app import main
from fastapi.testclient import TestClient

FORM = {"content-type": "application/x-www-form-urlencoded"}
sel = lambda t: re.search(r'<option value="(\d+)" selected', t).group(1)

with TestClient(main.app, follow_redirects=False) as cl:
    cl.post("/setup", content=urlencode({"password": "longenough1", "again": "longenough1"}), headers=FORM)
    check(sel(cl.get("/indexers").text) == "90", "with nothing picked yet the window is 90 days")
    check(main.VIEW_COOKIE not in cl.cookies, "...and nothing is remembered until you pick something")
    r = cl.get("/indexers?days=30&source=all&instance=all")
    check(sel(r.text) == "30" and main.VIEW_COOKIE in r.headers.get("set-cookie", ""), "picking 30 days on Indexers remembers it")
    check("httponly" in r.headers["set-cookie"].lower() and "samesite=lax" in r.headers["set-cookie"].lower(), "the cookie is HttpOnly and SameSite=Lax")
    check(sel(cl.get("/indexers").text) == "30", "coming back to Indexers keeps 30 days")
    check(sel(cl.get("/redundancy").text) == "30", "Redundancy uses the same remembered window")
    cl.get("/redundancy?days=180&source=radarr&instance=all")
    t = cl.get("/indexers").text
    check(sel(t) == "180" and re.search(r'<option value="radarr"\s+selected', t), "a window and app picked on Redundancy carry over to Indexers")
    check(sel(cl.get("/indexers?days=7").text) == "7", "a window in the address always wins")
    check(sel(cl.get("/redundancy").text) == "7", "...and becomes the remembered one")
    cl.cookies.set(main.VIEW_COOKIE, "junk")
    check(cl.get("/indexers").status_code == 200 and sel(cl.get("/indexers").text) == "90", "a broken cookie is ignored (back to 90 days)")
    cl.cookies.set(main.VIEW_COOKIE, "99999|evil|all")
    t = cl.get("/redundancy").text
    check(sel(t) == "90" and re.search(r'<option value="all"\s+selected', t), "a remembered window or app that is not on the menus falls back to the defaults")

with TestClient(main.app, follow_redirects=False) as other:
    other.post("/login", content=urlencode({"password": "longenough1"}), headers=FORM)
    check(sel(other.get("/indexers").text) == "90", "another browser has its own choice (90 days)")

print(f"{sum(ok)}/{len(ok)} checks passed")
sys.exit(0 if all(ok) else 1)
