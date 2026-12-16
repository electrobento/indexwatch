# Contributing

Thanks for helping. IndexWatch is a small hobby project, so keep changes focused.

## Bugs and ideas

Open an issue. For bugs, the template asks for your version and how your indexers reach Radarr/Sonarr. **Redact logs before pasting.** For security problems see [SECURITY.md](SECURITY.md) instead.

## Running it and the tests

Python 3.12. No front-end build step: templates are in `app/templates`, styles and script in `app/static`.

```
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
for t in tests/test_*.py; do .venv/bin/python "$t" || break; done
```

Each test file is a plain script that prints a pass count and exits non-zero on failure. What each one covers: `test_analysis`, `test_export`, `test_redundancy`, `test_revision` (a PROPER/REPACK does not outrank the same quality), `test_grabpage` (the Top badge and Not counted tags), `test_exportnames` (names in exports only when asked), `test_updates` (the update notice), `test_exclude` (excluding a grab, and the note when its own indexer returned nothing), `test_scheduling` (new check times only affect new grabs), `test_indexers` (merging indexers and the rename hint), `test_inactive` (hiding removed and disabled indexers), `test_failedskip` (no searching for failed downloads), `test_favicon`, `test_auth` (login, first-run setup, one-time import of the environment), `test_instances` (the Instances page), `test_settings` (the Settings page), `test_grabs` (search, filters, sorting and pages on the Grabs page), `test_wizard` (the setup guide), `test_logging` (the webhook token never appears in logs), `test_dbsafety` (a database that can't be read is never moved or replaced), `test_demo` (demo mode is read-only and refuses real data), `test_checkflags` (incomplete checks and check limits), `test_pricing` (pricing), `test_recheck` (running a check again, waiting after sleep, late early checks), `test_verdicts` (Marginal, the dev build label and `/health`), `test_grabretry` (a retry from another indexer is its own grab; the quality profile), `test_display` (grab page layout, the Run again button, 12-hour time, the start page), `test_confirmremoval` (Confirm removal and the Sync now buttons), `test_removed` (a download removed from the queue by hand shows as Removed), `test_formats` (custom format names on the grab page), `test_view` (the Indexers and Redundancy pages remember their filters), `test_reviewed` (marking an incomplete check as reviewed), `test_filterviews` (Save as default and Reset, the All time window, saved views and the Check still to run filter on the Grabs page). `tests/mock_radarr.py` and `tests/mock_sonarr.py` are fake servers for trying the app by hand.

To run the app locally: `.venv/bin/uvicorn app.main:app --port 8080` (set `DATA_DIR` to a scratch folder to keep your data separate).

## Pull requests

- Add or update a test for behavior you change.
- Keep the app self-contained: no external fonts, scripts, images or trackers.
- Integrations with other apps on the user's own network are welcome to experiment with. Anything that needs the internet will only be added for a very good reason; today the only internet call is the optional once-a-day update check (see `app/updates.py`).
- Keep it internal-only in spirit: do not add features that assume the app is public.
- AI-assisted contributions are welcome, but you are responsible for understanding and testing what you submit. Please say so in the pull request.
- By contributing you agree your work is released under the project's license, GPL-3.0-only.
