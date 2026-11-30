# Changelog

All notable changes are listed here. The format follows [Keep a Changelog](https://keepachangelog.com/), and versions follow [Semantic Versioning](https://semver.org/).

## [0.1.0] - 2026-11-29

First public release.

### Added
- Dashboard that rates each Usenet indexer from your Radarr and Sonarr grabs: decisive, top-ranked, import and failure rates, and a Keep / Drop candidate verdict.
- Re-search after each grab (default 5 minutes and 24 hours later) to record what every indexer offered.
- Joint redundancy page: what you would lose by dropping several indexers together.
- Grabs page with search, filters (outcome, indexer, instance, date range), sorting and pages.
- Any number of Radarr and Sonarr instances, added and tested in the browser.
- First-start setup guide: password, indexer setup check, connect, webhooks with a live check, timezone.
- Anonymised CSV and zip export for asking an AI or a friend for a second opinion.
- Light and dark themes, phone layout, bundled fonts and icons (no outside requests).
- Docker image for `amd64` and `arm64` on `ghcr.io`.

### Security
- A database that cannot be read at start (for example when the disk is full) is never renamed or replaced; IndexWatch stops with a clear error instead.
- Password sign-in with a growing lockout, and the webhook token is masked in logs.
- IndexWatch is for home networks only; do not expose it to the internet (see SECURITY.md).
