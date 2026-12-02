"""Favicon: served without a login (the login page needs it), linked on every page; the setup guide points to TRaSH Guides."""
import os, sys, tempfile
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
with TestClient(main.app, follow_redirects=False) as cl:
    s = cl.get("/setup")
    check('rel="icon" href="/favicon.ico"' in s.text and 'type="image/svg+xml"' in s.text and 'rel="apple-touch-icon"' in s.text, "the setup page (not logged in) links the favicon, the SVG and the touch icon")
    r = cl.get("/favicon.ico")
    check(r.status_code == 200 and r.headers["content-type"] == "image/x-icon" and r.content[:4] == b"\x00\x00\x01\x00", "/favicon.ico: an icon file, no login needed")
    r = cl.get("/static/favicon.svg")
    check(r.status_code == 200 and "<svg" in r.text and "M18 17V9" in r.text and "prefers-color-scheme:dark" in r.text, "favicon.svg: the same chart glyph as the header logo, with a dark-mode colour")
    r = cl.get("/static/apple-touch-icon.png")
    check(r.status_code == 200 and r.content[:8] == b"\x89PNG\r\n\x1a\n", "apple-touch-icon.png: a PNG")
    logo = main.T.env.get_template("_icons.html").render()
    check('<symbol id="i-brand" viewBox="0 0 24 24"><path d="M3 3v16a2 2 0 0 0 2 2h16" />' in logo and all(d in open(os.path.join(ROOT, "app/static/favicon.svg")).read() for d in ("M3 3v16a2 2 0 0 0 2 2h16", "M18 17V9", "M13 17V5", "M8 17v-3")),
          "the favicon uses exactly the paths of the logo next to the app title")
    cl.post("/setup", content=urlencode({"password": "longenough1", "again": "longenough1"}), headers=FORM)
    for path in ("/", "/grabs", "/settings", "/wizard/stack"):
        check('rel="icon" href="/favicon.ico"' in cl.get(path).text, f"{path}: favicon linked")
    t = cl.get("/wizard/stack").text
    check('href="https://trash-guides.info/" target="_blank" rel="noopener noreferrer">TRaSH Guides</a>' in t and "Optional: quality profiles and custom formats" in t, "setup guide: pointer to TRaSH Guides, opens in a new tab safely")
readme = open(os.path.join(ROOT, "README.md")).read()
check("[TRaSH Guides](https://trash-guides.info/)" in readme, "README: pointer to TRaSH Guides")
print(f"{sum(ok)}/{len(ok)} checks passed"); sys.exit(0 if all(ok) else 1)
