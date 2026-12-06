# Security, privacy, backups and upgrading

## Security and privacy

**Internal use only.** IndexWatch is designed for a trusted home network. Do not expose it to the public internet, with or without a reverse proxy in front. Reasons: a single shared password, no two-factor sign-in, no HTTPS of its own, and a login lockout that is global (anyone who can reach the login page can keep you locked out by guessing wrong). To use it away from home, connect to your network with a VPN. A reverse proxy with HTTPS on your own LAN is fine.

- **What is stored, and where:** everything lives in the data volume (`/data`). It holds your Radarr/Sonarr **API keys in plain text** (IndexWatch has to send them), the dashboard password as a salted scrypt hash, and the webhook token. Treat the volume and any backup of it like a password file. The CSV exports never contain API keys, and API keys are never written to the logs.
- **Logs:** the webhook token is part of the webhook address, so it would appear in the container's access log. IndexWatch masks it (`token=***`). Even so, read your logs before pasting them into a bug report.
- **Cookies:** the session cookie is marked Secure automatically when served over HTTPS (including `X-Forwarded-Proto: https` from your proxy).
- **Webhooks:** anyone who knows the webhook token can send fake events to IndexWatch. If it leaks, create a new one on Settings, Webhook token, and update the webhook address in each Radarr/Sonarr.
- **No telemetry:** apart from your Radarr and Sonarr, the only thing IndexWatch contacts is GitHub, about once a day, to see whether a newer version is available. That request carries nothing about your setup, only the app name and version. Turn it off under Settings, Updates and IndexWatch has no internet features at all. The pages load no outside fonts, scripts or images.

To report a security problem, see [SECURITY.md](../SECURITY.md).


## Backups and upgrading

The database runs in WAL mode, so `indexwatch.db` alone can be incomplete while the app is running. Stop the container first and copy the whole data volume, or copy `indexwatch.db`, `indexwatch.db-wal` and `indexwatch.db-shm` together. A clean stop folds everything into the main file.

To upgrade, back up first, then `docker compose pull && docker compose up -d`. The database is upgraded in place on start. Changes between versions are listed in [CHANGELOG.md](../CHANGELOG.md).

**Update notice:** about once a day IndexWatch asks GitHub for the latest release. When yours is older, a notice at the top of every page says so, with a link to what's new and the command above (you can hide it for that version). The check can be turned off under Settings, Updates, and it never runs in demo mode or in an image you built yourself. The update itself is always done in Docker.
