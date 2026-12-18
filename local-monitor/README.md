# HomeClaw monitoring connector

This first hardware connection serves the existing Fox Optimiser app locally,
adds a measured-readings panel and records selected Home Assistant snapshots in
SQLite for up to 400 days. It does **not** populate the financial calendar, derive
half-hour energy from instantaneous power, calculate battery savings, or control
the battery. Home Assistant and FoxCloud integrations must already be working.
Solar uses `sensor.foxess_solar_power`, not the unused PV inputs. Site load is not
labelled house-only until EV wiring/scope is verified.

The connector makes one authenticated GET to `/api/states` every minute. FoxCloud
itself still updates on its configured interval. Only the listed numeric sensors,
units and timestamps are persisted or served. Unknown is never converted to zero.
No settings/services endpoints, redirects, arbitrary proxy, or Docker socket.
The HA token may have write permissions: the connector is read-only by implementation,
not a claim that Home Assistant issued a read-only token. A dedicated non-admin
Home Assistant user is preferable where supported.

## Install on HomeClaw

Download this repository to a new directory on HomeClaw (public code only):

```bash
git clone https://github.com/roster-buddy/FOX-OPTIMISER.git "$HOME/fox-optimiser"
cd "$HOME/fox-optimiser"
python3 local-monitor/configure.py
```

The setup prompts privately for the NEW HA long-lived token and a separate local
app password. Input is hidden. Do not send either in chat. Configuration is stored
outside the repository in `~/.fox-optimiser/config.json` with owner-only permissions.
Do not put it in `/config/www`, git, browser storage, or a public share.

Start using Docker (Python image supports ARM64):

```bash
sudo docker run -d --name fox-optimiser-monitor --restart unless-stopped \
  --user "$(id -u):$(id -g)" --read-only --cap-drop ALL \
  --security-opt no-new-privileges --tmpfs /tmp \
  -p 192.168.0.32:8099:8099 \
  --mount "type=bind,src=$HOME/fox-optimiser,dst=/app,readonly" \
  --mount "type=bind,src=$HOME/.fox-optimiser,dst=/data" \
  python:3.13-alpine python /app/local-monitor/server.py
```

Open `http://192.168.0.32:8099/`, username `fox`, using the separate app password.
This uses HTTP and HTTP Basic authentication on a **trusted private home LAN**,
like the existing HA URL. Do not port-forward, publish or expose this port. Use
HTTPS/VPN before remote or untrusted-network use. No CORS access from public Pages.
App token stays server-side. Database contains private home energy readings.

Verify the panel against HA, then leave it running for at least one FoxCloud
update interval. A successful GET does not prove sensor freshness: sensor timestamps
are displayed and flagged separately. Verify recovery after restarting this container.
The public Pages site remains a demonstration; use the local URL for telemetry.
Disable the four FoxESS control entities in HA separately if desired; do not toggle
the scheduler or change SoC/work-mode values as a substitute for disabling an entity.

## Stop / rollback

```bash
sudo docker stop fox-optimiser-monitor
sudo docker rm fox-optimiser-monitor
```

This preserves private configuration and snapshots, and leaves HA/Octopus untouched.
Revoke the dedicated HA token if retiring the connector. A future accounting adapter
must use correctly aligned, metered interval history and dated tariffs; these samples
alone cannot establish billable energy, battery origin, EV exclusion or payback.

## Checks

```bash
python3 -m unittest discover -s local-monitor -p 'test_*.py'
node --check monitor-ui.js
```
