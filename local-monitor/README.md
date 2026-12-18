# HomeClaw monitoring connector

This hardware connection serves the existing Fox Optimiser app locally,
adds a measured-readings panel and records selected Home Assistant snapshots in
SQLite for up to 400 days. It retains validated Octopus half-hour energy and the rate applicable to each interval,
and populates calendar days only when the full 23:30-to-23:30 period is present.
It does not derive energy from instantaneous power, calculate unverified battery
savings, or control the battery. Home Assistant and FoxCloud integrations must already be working.
Solar uses `sensor.foxess_solar_power`, not the unused PV inputs. Site load is not
labelled house-only until EV wiring/scope is verified.

Ohme snapshots include `sensor.ohme_home_pro_power` and the user-created
`sensor.ohme_home_pro_ohme_ev_energy_estimated` Integral helper. The latter is
explicitly marked `estimated_from_power`: its cumulative kWh begin at helper
creation, not midnight, and cannot backfill previous charging. Neither sensor
is promoted to verified EV/grid interval accounting or subtracted from site load.
The charge-slots sensor is displayed as reported time ranges only, with sensor
timestamps. It supplies no dates, so the monitor does not infer today/tomorrow,
convert the ranges into dated dispatch instructions or treat planned charging as
delivered energy. Missing or invalid schedule text remains unavailable.

The connector makes one authenticated GET to `/api/states` every minute. FoxCloud
itself still updates on its configured interval. Only the listed numeric sensors,
units, timestamps and validated cost-interval fields are persisted or served. Unknown is never converted to zero.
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
  -p 192.168.0.32:8100:8099 \
  --mount "type=bind,src=$HOME/fox-optimiser,dst=/app,readonly" \
  --mount "type=bind,src=$HOME/.fox-optimiser,dst=/data" \
  python:3.13-alpine python /app/local-monitor/server.py
```

Open `http://192.168.0.32:8100/`, username `fox`, using the separate app password.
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

## Dated accounting

`/api/accounting` requires the same local login. Whitelisted Octopus cost sensor
attributes supply start/end, measured kWh and applicable GBP/kWh rates. Invalid,
gapped, duplicated or inconsistent batches are rejected. Intervals are stored once
by direction and start time; corrected provider records replace the same interval.
The provider standing charge is separated from energy costs, never added twice.
No Charge Pack credits are inferred. Provider reporting periods are displayed
with their actual timestamps; the calendar retains Europe/London 23:30 boundaries
and needs adjacent source days. Historical HA recorder backfill is not implemented.
A late or missing provider batch therefore leaves gaps visible. Missing EV, battery
source costs, opening inventory and losses keep savings and payback unavailable.

Update an existing installation with `git -C "$HOME/fox-optimiser" pull --ff-only`,
then `sudo docker restart fox-optimiser-monitor`. Configuration and stored readings
remain outside the code directory. New tables are created without deleting snapshots.


### Octopus meter backfill from battery installation

`local-monitor/backfill.py` downloads both configured electricity meters from
5 October 2026 midnight Europe/London (4 October 23:00 UTC). Credentials must be
provided as a JSON object with `api_key` and `account_id` on stdin, privately
piped from the existing HA configuration. They are not persisted or logged.
Only authenticated GET requests to the Octopus API origin are allowed; redirects
are rejected. The command validates all downloaded batches before committing,
deduplicates intervals and leaves prior validated provider costs intact.

Raw import readings do not prove the applicable billed Intelligent discount.
They remain measured kWh with no confirmed rate unless matched to existing
dated cost-sensor records. Export rates are fetched from account agreement dates
and product history, including VAT and negative prices. Ambiguous export rates
and conflicting meter corrections block pricing rather than guessing. The
backfill display reports counts, dates and pricing coverage, not battery savings.
Current-day missing or late meter data is not filled in. Rerunning the same command
updates interval keys rather than duplicating them. No gas readings are collected.
