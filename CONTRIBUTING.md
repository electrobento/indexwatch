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

Each test file is a plain script that prints a pass count and exits non-zero on failure. `tests/mock_radarr.py` and `tests/mock_sonarr.py` are fake servers for trying the app by hand.

To run the app locally: `.venv/bin/uvicorn app.main:app --port 8080` (set `DATA_DIR` to a scratch folder to keep your data separate).

## Pull requests

- Add or update a test for behavior you change.
- Keep the app self-contained: no external fonts, scripts, images or trackers, and no network calls other than to the user's Radarr/Sonarr and the optional once-a-day update check (see `app/updates.py`).
- Keep it internal-only in spirit: do not add features that assume the app is public.
- AI-assisted contributions are welcome, but you are responsible for understanding and testing what you submit. Please say so in the pull request.
- By contributing you agree your work is released under the project's license, GPL-3.0-only.
