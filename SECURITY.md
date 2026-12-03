# Security policy

## Supported versions

Only the latest release (the `latest` and `cuda` images on GHCR) gets security fixes. Please update before reporting.

## Reporting a vulnerability

**Please don't open a public issue or discussion for security problems.**

Report it privately through GitHub: the repository's **Security** tab → **Report a vulnerability**. Include:

- what an attacker could do, and what access they need (on your LAN, logged in, with the API key…)
- steps to reproduce, or a proof of concept
- the Subarr version (shown in Settings, or at `/api/status`)

You should get a reply within a week. Once a fix is released, the advisory is published with credit to you, unless you'd rather stay anonymous.

## Scope

In scope: the Subarr web app and API, how it handles your Sonarr/Radarr/Bazarr/Dubbarr credentials, the files it writes, and the Docker images.

Out of scope: running Subarr open to the internet without a reverse proxy or VPN, and weaknesses in Sonarr, Radarr, Bazarr, Whisper or ffmpeg themselves (report those upstream).

## Hardening tips

- Keep Subarr on your LAN or behind a VPN or reverse proxy with authentication. Don't port-forward 6464.
- Keep login turned on (Settings → Security). *External* auth is only for a proxy that already checks logins.
- Treat the API key like a password. Regenerate it in Settings → Security if it leaks, then update Dubbarr and your Sonarr/Radarr webhooks.
- The images run as a non-root user (`PUID`/`PGID`). `docker-compose.yml` and the Kubernetes manifests also use a read-only root filesystem, drop capabilities and set `no-new-privileges`.
