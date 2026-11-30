# Security

## Intended use: internal network only

IndexWatch is built for a trusted home network. **Do not expose it to the public internet**, with or without a reverse proxy. This is a design limit, not a bug to be fixed with configuration:

- There is one shared password, no usernames and no two-factor sign-in.
- It has no HTTPS of its own.
- The login lockout is global. Anyone who can reach the login page can keep the owner locked out by guessing wrong.
- Your Radarr/Sonarr API keys are stored in plain text in the data volume, because IndexWatch must send them.

To use it away from home, connect to your home network with a VPN such as WireGuard or Tailscale instead of port-forwarding. Putting a reverse proxy with HTTPS in front of it on your own LAN is fine.

Treat the data volume and any backup of it like a password file.

The one exception is **demo mode** (`DEMO_MODE=1`, see [docs/DEMO.md](docs/DEMO.md)). It is built to be public: it holds only invented data and no credentials, is read-only, makes no outside connections (it never checks for updates) and refuses to start next to a real database. Never use it, or expose any IndexWatch, to share your real data.

## Reporting a vulnerability

Please report problems that matter on a home network (for example a way to read data without the password, or to run code through the app) privately, using GitHub's **Report a vulnerability** button on this repository's Security tab (private vulnerability reporting). Please do not open a public issue for these.

Include the version, what you did and what happened. This is a hobby project maintained by one person, so replies may take a few days.

Reports that only say it is unsafe when exposed to the internet are already covered above.

## Supported versions

Only the latest release gets fixes.
