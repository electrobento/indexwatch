"""Settings page: validation, live effect without a restart, defaults, token regeneration."""
import os, sys, tempfile
ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
sys.path.insert(0, ROOT)
os.environ.update({"DATA_DIR": tempfile.mkdtemp()})
ok = []
def check(c, msg):
    ok.append(bool(c)); print(("PASS " if c else "FAIL ") + msg)
from urllib.parse import urlencode
from app import analysis, config as cfg, db, main, settings, store
from fastapi.testclient import TestClient

GOOD = {"probe_offsets": "10m, 12h", "sync_minutes": "7", "backfill_days": "30", "min_sample": "50",
        "ignorable_rejections": "In Queue\nexisting file\n\n in queue ", "tz": "America/Denver", "public_url": "http://indexwatch:8080/"}

# ---------------------------------------------------------------- validation (pure)
c, e = settings.validate(GOOD)
check(not e and c["probe_offsets"] == "10m,12h" and c["ignorable_rejections"] == "in queue,existing file" and c["public_url"] == "http://indexwatch:8080" and c["tz"] == "America/Denver",
      f"valid values accepted and tidied (lower-case, duplicates and blanks dropped, trailing slash removed): {c}")
bad = lambda **kw: settings.validate({**GOOD, **kw})[1]
check("probe_offsets" in bad(probe_offsets=""), "check times: empty refused")
check("probe_offsets" in bad(probe_offsets="5 minutes"), "check times: bad unit refused")
check("probe_offsets" in bad(probe_offsets="24h, 5m"), "check times: must go shortest first")
check("probe_offsets" in bad(probe_offsets="5m, 5m"), "check times: no repeats")
check("probe_offsets" in bad(probe_offsets="10s"), "check times: under a minute refused")
check("probe_offsets" in bad(probe_offsets="31d"), "check times: over 30 days refused")
check("probe_offsets" in bad(probe_offsets="1m,2m,3m,4m,5m"), "check times: more than four refused")
check(not bad(probe_offsets="90m"), "check times: a single time is allowed")

# two fields: an optional early check and a final check
TWO = {k: v for k, v in GOOD.items() if k != "probe_offsets"}
two = lambda **kw: settings.validate({**TWO, "early_check": "5m", "final_check": "24h", **kw})
c2, e2 = two()
check(not e2 and c2["probe_offsets"] == "5m,24h", "two fields: early and final are stored as one list, as before")
c2, e2 = two(early_check="")
check(not e2 and c2["probe_offsets"] == "24h", "two fields: an empty early check means a single check")
c2, e2 = two(early_check=" 10M ", final_check="12H")
check(not e2 and c2["probe_offsets"] == "10m,12h", "two fields: upper case and spaces are tidied")
check("final_check" in two(final_check="")[1], "two fields: the final check is required")
check("early_check" in two(early_check="24h")[1] and "shorter" in two(early_check="24h")[1]["early_check"], "two fields: early must be shorter than final (equal refused)")
check("early_check" in two(early_check="2d")[1], "two fields: early longer than final refused")
check("early_check" in two(early_check="5 minutes")[1] and "final_check" in two(final_check="soon")[1], "two fields: bad units refused, each on its own field")
check("early_check" in two(early_check="30s")[1] and "final_check" in two(final_check="31d")[1], "two fields: under a minute and over 30 days refused")
check(all(k in bad(sync_minutes="0", backfill_days="x", min_sample="-3") for k in ("sync_minutes", "backfill_days", "min_sample")), "numbers: zero, text and negatives refused")
check("tz" in bad(tz="Mars/Olympus") and "tz" in bad(tz=""), "timezone: unknown or empty refused")
check("public_url" in bad(public_url="indexwatch:8080") and "public_url" in bad(public_url="javascript:alert(1)") and not bad(public_url=""), "address: must be http(s), blank allowed")
check("ignorable_rejections" in bad(ignorable_rejections="x" * 200), "ignored rejections: absurdly long phrase refused")

# ---------------------------------------------------------------- through the real app
FORM = {"content-type": "application/x-www-form-urlencoded"}
def post(cl, path, **kw): return cl.post(path, content=urlencode(kw), headers=FORM)
with TestClient(main.app, follow_redirects=False) as cl:
    check(cl.get("/settings").status_code == 303, "page needs the login")
    post(cl, "/setup", password="longenough1", again="longenough1")
    r = cl.get("/settings"); check(r.status_code == 200 and "Early check (optional)" in r.text and "Final check" in r.text and "Settings</a>" in r.text, "page renders, Settings is in the menu")
    check('name="early_check" value="5m"' in r.text and 'name="final_check" value="24h"' in r.text and 'value="30"' in r.text, "shows the current values (defaults on a fresh install)")
    # invalid -> nothing stored (all or nothing)
    r = post(cl, "/settings", **{**GOOD, "min_sample": "abc", "sync_minutes": "7"})
    check(r.status_code == 400 and "must be a number" in r.text and 'value="abc"' in r.text and cfg.SYNC_MINUTES != 7.0 and settings.get("min_sample") == "30", "invalid entry: message shown, typed values kept, nothing saved")
    # changing check times needs a confirmation
    r = post(cl, "/settings", **GOOD)
    check(r.status_code == 400 and "only affects new grabs" in r.text and "I understand" in r.text and settings.get("probe_offsets") == "5m,24h", "changed check times need a confirmation; nothing saved yet")
    old_labels = (cfg.OFFSETS[0][0], cfg.OFFSETS[-1][0])
    r = post(cl, "/settings", **GOOD, confirm_offsets="1")
    check(r.status_code == 303 and r.headers["location"] == "/settings?done=saved", "confirmed save succeeds")
    # live: the running configuration changed without a restart
    check(cfg.OFFSETS == [("10m", 600), ("12h", 43200)] and cfg.SYNC_MINUTES == 7.0 and cfg.BACKFILL_DAYS == 30 and cfg.MIN_SAMPLE == 50, f"running config updated at once: {cfg.OFFSETS} sync {cfg.SYNC_MINUTES} min {cfg.MIN_SAMPLE}")
    check(cfg.IGNORABLE == ["in queue", "existing file"] and not analysis.eligible(["Release is a not an upgrade"], cfg.IGNORABLE) and analysis.eligible(["Existing file on disk"], cfg.IGNORABLE),
          "ignored-rejection list is live: 'not an upgrade' now disqualifies, 'existing file' still does not")
    check(store.TZ_NAME == "America/Denver" and store.tz_abbrev() in ("MST", "MDT"), f"timezone live: {store.tz_abbrev()}")
    page = cl.get("/settings?done=saved").text
    check("Settings saved" in page and 'name="early_check" value="10m"' in page and 'name="final_check" value="12h"' in page and 'value="http://indexwatch:8080"' in page, "page shows the saved values and a confirmation")
    # saving without touching the check times needs no confirmation
    r = post(cl, "/settings", **{**GOOD, "min_sample": "60"}); check(r.status_code == 303 and cfg.MIN_SAMPLE == 60, "other changes save without the confirmation")
    # stored, so a restart would see them
    cfg.MIN_SAMPLE = 1; cfg.OFFSETS = [("x", 1)]; settings.apply()
    check(cfg.MIN_SAMPLE == 60 and cfg.OFFSETS[0][0] == "10m", "values come back from the database on apply (what a restart does)")
    # restore defaults
    r = post(cl, "/settings/defaults"); check(r.status_code == 400 and "change the check times" in r.text and cfg.MIN_SAMPLE == 60, "restore defaults: needs confirming because it changes check times")
    r = post(cl, "/settings/defaults", confirm_offsets="1")
    check(r.status_code == 303 and cfg.OFFSETS == [("5m", 300), ("24h", 86400)] and cfg.MIN_SAMPLE == 30 and cfg.SYNC_MINUTES == 5.0 and cfg.BACKFILL_DAYS == 90 and cfg.IGNORABLE[0] == "in queue" and len(cfg.IGNORABLE) == 9,
          "restore defaults: tuning values back to defaults")
    check(store.TZ_NAME == "America/Denver" and settings.get("public_url") == "http://indexwatch:8080", "restore defaults: timezone and address untouched")
    # instances page uses the saved address
    post(cl, "/instances/add", app="radarr", name="A", url="http://127.0.0.1:9", api_key="k", action="save_anyway")
    page = cl.get("/instances").text
    tok = settings.get("webhook_token")
    check(f'value="http://indexwatch:8080/webhook/radarr?token={tok}"' in page and "Settings &rarr; Webhooks" in page and "wbase" not in page and "Address Radarr and Sonarr use" not in page, "Instances page builds webhook addresses from the Settings address; it has no address box of its own")
    post(cl, "/settings", **{**settings.current(), "public_url": ""}); page = cl.get("/instances").text
    check("http://testserver/webhook/radarr?token=" in page, "blank saved address falls back to the browser's")
    # token
    r = cl.get("/settings"); check(tok in r.text, "token is shown (inside a collapsed section)")
    check(cl.post(f"/webhook/radarr?token={tok}", json={"eventType": "Test"}).status_code == 200, "old token works")
    r = cl.post("/settings/token"); new = settings.get("webhook_token")
    check(r.status_code == 303 and new != tok and len(new) >= 16 and cfg.WEBHOOK_TOKEN == new, "regenerating creates a new token, live")
    check(cl.post(f"/webhook/radarr?token={tok}", json={"eventType": "Test"}).status_code == 401 and cl.post(f"/webhook/radarr?token={new}", json={"eventType": "Test"}).status_code == 200,
          "the old token is refused at once, the new one works")
    check("Leave these alone unless you understand the impact" in cl.get("/settings").text, "Rejections tab carries the warning")
    check("update the webhook address" in cl.get("/settings?done=token").text.lower(), "page tells you to update the webhooks")
    check("NZBHydra" not in cl.get("/settings").text and "cache" not in cl.get("/settings").text.lower(), "Checks tab no longer mentions NZBHydra or caching")
    # ---- each section saves on its own
    page = cl.get("/settings").text
    secs = ("checks", "syncing", "display", "rejections", "webhooks")
    check(all(f'name="section" value="{x}"' in page for x in secs) and page.count("<form") >= 7 and 'data-tab="all"' in page, "page has one form per section, plus the tab list with All settings")
    check('<a href="/wizard" class="guide">Setup guide</a>' in page, "the Settings menu has a Setup guide item that opens the guide")
    before = settings.current()
    r = post(cl, "/settings", section="syncing", sync_minutes="9", backfill_days="45")
    after = settings.current()
    check(r.status_code == 303 and r.headers["location"] == "/settings?done=saved#syncing" and after["sync_minutes"] == "9" and after["backfill_days"] == "45", "syncing section saves and returns to its own tab")
    check(all(after[k] == before[k] for k in ("probe_offsets", "min_sample", "tz", "ignorable_rejections", "public_url")), "saving one section leaves every other setting alone")
    check(cfg.SYNC_MINUTES == 9.0 and cfg.BACKFILL_DAYS == 45, "section save is live")
    r = post(cl, "/settings", section="syncing", sync_minutes="zero", backfill_days="45")
    check(r.status_code == 400 and "must be a number" in r.text and 'data-start="syncing"' in r.text and settings.get("sync_minutes") == "9", "bad value in a section: that tab reopens with the message, nothing saved")
    r = post(cl, "/settings", section="display", tz="Europe/Paris"); check(r.status_code == 303 and settings.get("tz") == "Europe/Paris" and settings.get("sync_minutes") == "9", "display section saves the timezone only")
    r = post(cl, "/settings", section="display", tz="Mars/Olympus"); check(r.status_code == 400 and 'data-start="display"' in r.text and settings.get("tz") == "Europe/Paris", "bad timezone: refused, display tab reopens")
    r = post(cl, "/settings", section="checks", early_check="7m", final_check="20h", min_sample="40")
    check(r.status_code == 400 and 'data-start="checks"' in r.text and "I understand" in r.text and settings.get("probe_offsets") != "7m,20h", "checks section: changing check times still asks for confirmation")
    r = post(cl, "/settings", section="checks", early_check="7m", final_check="20h", min_sample="40", confirm_offsets="1")
    check(r.status_code == 303 and settings.get("probe_offsets") == "7m,20h" and settings.get("min_sample") == "40", "checks section saves after confirming")
    r = post(cl, "/settings", section="checks", early_check="7m", final_check="20h", min_sample="25"); check(r.status_code == 303 and settings.get("min_sample") == "25", "checks section without a time change needs no confirmation")
    r = post(cl, "/settings", section="rejections", ignorable_rejections="only this"); check(r.status_code == 303 and cfg.IGNORABLE == ["only this"] and settings.get("min_sample") == "25", "rejections section saves on its own")
    r = post(cl, "/settings", section="webhooks", public_url="http://x.example:1/"); check(r.status_code == 303 and settings.get("public_url") == "http://x.example:1", "webhooks section saves the address")
    r = post(cl, "/settings", section="webhooks", public_url="nope"); check(r.status_code == 400 and 'data-start="webhooks"' in r.text, "bad address: webhooks tab reopens")
    r = post(cl, "/settings", section="syncing", sync_minutes="9", backfill_days="45", min_sample="999", tz="Mars/Olympus")
    check(r.status_code == 303 and settings.get("min_sample") == "25" and settings.get("tz") == "Europe/Paris", "fields from other sections in a section post are ignored")
    r = post(cl, "/settings/defaults"); check(r.status_code == 400 and 'data-start="defaults"' in r.text and "change the check times" in r.text and "I understand" in r.text, "restore defaults: confirmation shown inside its own tab")
    r = post(cl, "/settings", section="syncing", sync_minutes="9", backfill_days="45", view="all"); check(r.status_code == 303 and r.headers["location"] == "/settings?done=saved#all", "saved from the All settings view: returns to it")
    r = post(cl, "/settings", section="syncing", sync_minutes="x", backfill_days="45", view="all"); check(r.status_code == 400 and 'data-start="all"' in r.text, "error from the All settings view: stays in it")
    # two check fields: a single check, the error messages, and older setups with more than two times
    post(cl, "/settings", section="checks", early_check="7m", final_check="20h", min_sample="25", confirm_offsets="1")
    r = post(cl, "/settings", section="checks", early_check="", final_check="24h", min_sample="25")
    check(r.status_code == 400 and "I understand" in r.text, "emptying the early check is a change: it asks for confirmation")
    r = post(cl, "/settings", section="checks", early_check="", final_check="24h", min_sample="25", confirm_offsets="1")
    check(r.status_code == 303 and settings.get("probe_offsets") == "24h" and cfg.OFFSETS == [("24h", 86400)], "an empty early check saves a single check")
    page = cl.get("/settings").text
    check('name="early_check" value=""' in page and 'name="final_check" value="24h"' in page, "the page shows an empty early check and the final check")
    r = post(cl, "/settings", section="checks", early_check="24h", final_check="24h", min_sample="25")
    check(r.status_code == 400 and "must be shorter" in r.text and 'data-start="checks"' in r.text and settings.get("probe_offsets") == "24h", "early not shorter than final: refused with a message on the field, nothing saved")
    r = post(cl, "/settings", section="checks", early_check="5m", final_check="", min_sample="25")
    check(r.status_code == 400 and "Enter the final check time" in r.text, "an empty final check is refused")
    settings.put("probe_offsets", "5m, 1h, 24h"); settings.apply()
    page = cl.get("/settings").text
    check("You have more check times saved" in page and "drops 1h" in page and 'name="early_check" value="5m"' in page and 'name="final_check" value="24h"' in page,
          "three saved times: the page shows the first and last and warns that saving drops the middle one")
    check(cfg.OFFSETS == [("5m", 300), ("1h", 3600), ("24h", 86400)], "three saved times keep running as they are until the section is saved")
    r = post(cl, "/settings", section="checks", early_check="5m", final_check="24h", min_sample="25")
    check(r.status_code == 400 and "I understand" in r.text and settings.get("probe_offsets") == "5m, 1h, 24h", "saving drops the middle time only after confirming")
    r = post(cl, "/settings", section="checks", early_check="5m", final_check="24h", min_sample="25", confirm_offsets="1")
    check(r.status_code == 303 and settings.get("probe_offsets") == "5m,24h" and "more check times" not in cl.get("/settings").text, "confirmed: the middle time is dropped and the warning is gone")
    settings.put("probe_offsets", "5M, 24H"); settings.apply()
    r = post(cl, "/settings", section="checks", early_check="5m", final_check="24h", min_sample="25")
    check(r.status_code == 303, "the same times written differently (case, spaces) need no confirmation")
    r = cl.post("/settings/token"); check(r.headers["location"] == "/settings?done=token#token", "new token returns to the token tab")
    # escaping
    r = post(cl, "/settings", **{**settings.current(), "tz": "<script>x</script>"})
    check(r.status_code == 400 and "<script>x</script>" not in r.text, "typed values are escaped when shown back")
print(f"\n{sum(ok)}/{len(ok)} checks passed"); sys.exit(0 if all(ok) else 1)
