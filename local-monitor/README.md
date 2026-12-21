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
and needs adjacent source days. The optional recorder recovery below fills retained dated cost-sensor records.
A late or missing provider batch still leaves gaps visible. Missing EV, battery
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


### Financial accounting adapter

The authenticated local dashboard now shows the complete-day import/export
ledger, energy P&L, standing charges and explicitly dated Charge Pack credits
separately, by accounting day, month and since installation. The date ending at
23:30 uses the preceding day’s 23:30 boundary, including DST. A missing half-hour
or unconfirmed import rate keeps the corresponding monetary day unavailable.
Each monthly/lifetime subtotal displays its coverage; the installation day
may be partial. The 12p comparison values **all metered export** at a hypothetical
fixed 12p/kWh, then compares it with historically applicable export receipts.
It is not proof of solar origin, Agile counterfactual prices or battery gain.
The existing payback core uses verified battery benefits only; absent
source-specific measurements and opening storage-cost inventory it stays unavailable.

Fox cloud and Ohme cumulative counter changes over the most recent seven days
appear separately as diagnostics. Counter changes are not time-aligned meter
intervals. The energy residual is not battery conversion loss; the EV integral is
not a verified EV meter. Never use these diagnostics to infer household savings,
force-export profit or solar-origin payback. Existing 400-day raw snapshot
retention remains unchanged; financial meter and tariff records are no longer
pruned after 400 days, preserving lifetime financial history.

### Recover HA recorder cost history (read only)

After updating and restarting the existing container, run:
```bash
sudo docker exec fox-optimiser-monitor python /app/local-monitor/history.py
```
This uses the private existing HA config to GET the previous import cost and
export income sensors' retained history (14 days, one request per day).
No token or account metadata is sent to the browser. Each cost batch must pass
the interval validator before any missing rows are inserted. Existing priced rows
are not replaced by recorder recovery. Expired recorder history, unavailable
attributes and missing rows remain unavailable. No changes to HA or battery
settings. The command can be rerun; a failure leaves existing data intact.

### Dated Charge Pack credits

Credits are independent bill adjustments, not import-rate reductions or export
income. Only import actual dated bill lines, as private JSON stdin to
`python /app/local-monitor/credits.py` inside the existing container. Format:
`[{"id":"stable-line-id","day":"2026-11-05","kind":"charge-pack","gbp":1.23}]`
(example only, not an actual credit). Rerunning identical lines is idempotent;
conflicting reuse of an ID rejects the import. Signed corrections use unique
identifiers. Missing credit dates are unknown until the bill evidence is supplied.
The public preview never sees any local records.

### Octopus supplier-estimated pricing and statement reconciliation

The optional Kraken importer retrieves the supplier's half-hour consumption
statistics, including Home Low/Standard and EV Low/Standard categories. It
requires tax-inclusive GBP estimates (the API amount is in fractional pence)
and a complete matching energy split. Kraken may omit inactive billing categories;
known omitted categories have zero allocation only when at least one explicit
category is present and all reported category energy reconciles to the meter. No
missing or malformed monetary amount is treated as zero. Every interval is matched to the existing
raw Octopus import meter. Corrections invalidate mismatched estimates rather
than silently repricing. Estimates are retained in a **separate table**;
actual Home Assistant/provider rate records remain unchanged. Supplier billing
categories do not prove the physical homes/EV/battery circuits or storage origin.

To refresh actual meter readings then fetch supplier estimates from installation:
```bash
bash "$HOME/fox-optimiser/local-monitor/sync_octopus.sh"
```
For subsequent incremental pricing refreshes, append `--recent` (21 days;
meter readings are still refreshed from installation). The helper streams
existing credentials from the local HA container directly into the authenticated
read-only API clients; it never puts them into command-line arguments, browser
state, files, or console output. The GraphQL authentication mutation only obtains
a token; measurement retrieval uses a fixed read query. No energy device
settings or service calls are made. To enable the optional daily timer on
a systemd HomeClaw host, use the installer below.

The dashboard includes separate supplier-estimated import and Home/EV costs,
estimated standing charges, matched-day net energy result including documented
Charge Pack rewards, and net result after standing where complete. Positive net
means export/reward receipts exceed costs. Rewards are on their original posted
calendar dates; they are included exactly once and never projected into a future
Agile tariff. Rewards on unmatched dates remain in the separate credit total.
The two net metrics can have different coverage. These are subtotals of matched
days, not final bills, and are separate from the battery-origin payback model.

For statement reconciliation, pipe a private JSON array to
`python /app/local-monitor/statements.py` in the monitor container. Each line
has `id`, `startDay`, `endDay` (exclusive local calendar midnight),
`importKwh`, `importGbp`, `exportKwh`, `exportGbp`, `standingGbp`.
Identical imports are idempotent; conflicting IDs are rejected. Statement totals
are not spread across missing half-hours. Aggregate comparison tolerances are
0.11 kWh and £0.05 to accommodate bill rounding; even a match does not convert
estimated intervals into final bill amounts. Statement data remains private.

Source: Kraken measurement statistics documentation defines estimatedAmount
as minor currency units and explicitly distinguishes estimates from accounting
records. The Octopus web consumption CSV for the same sample confirmed this
unit convention. No physical allocation or loss is inferred.

The importer also attempts a private read of posted account transactions for
the exact titles “Charge Pack reward” and “Points redeemed for account credit”.
Posted, unheld, non-reversed credits count in both combined investment recovery
and the electricity ledger, whether or not they have appeared on an issued bill. Credits count in both separate views, not twice in
one total. Existing manually documented lines are matched by category, posted
date and amount (including duplicate-count multiplicity); conflicts retain
the statement amount with a reconciliation warning. A successful complete
refresh supersedes older unbilled entries, including reversals and items no
longer returned. If a query fails, stored records are retained. Other credits,
payments, unredeemed points and future rewards are excluded. Provider IDs
are not sent to the dashboard. Posting dates can precede completion of the
energy accounting day; these appear as credit-only entries with their posted credit amount. The legacy on-disk pending status means not yet on an issued bill, not a pending reward; it is included immediately.


### Daily Octopus refresh (HomeClaw systemd)
After one complete historical import, run:

```bash
bash "$HOME/fox-optimiser/local-monitor/install_sync_timer.sh"
sudo systemctl start fox-optimiser-sync.service
```

The installer copies the audited sync wrapper and service/timer files to
root-owned host locations; it does not execute a user-writable checkout as
root on each timer tick. The timer runs at 10:15 and 18:15 Europe/London daily and
catches missed runs after startup. It refreshes meter history and the most
recent 21 days of supplier prices, plus posted rewards. A full historical
rerun remains available through `sudo /usr/local/sbin/fox-optimiser-sync`.
The installed wrapper uses a host lock to prevent simultaneous timer/manual
refreshes. No credentials are written to disk by the wrapper and no HA
service or battery control endpoint is called. Docker access is the same
local access already used for the manual refresh; no Docker socket is
mounted into the monitor container.

The authenticated dashboard reports the last attempt and last successful
refresh. An unsuccessful refresh retains the previous data, and a stuck
running status is surfaced after 20 minutes. Meter records, validated prices,
estimates and posted rewards are idempotently maintained by their importers;
a successful refresh does not guarantee that the supplier has published all
current intervals. Coverage remains explicit.

To inspect or stop the timer without deleting records:

```bash
sudo systemctl list-timers --all fox-optimiser-sync.timer
sudo journalctl -u fox-optimiser-sync.service -n 30 --no-pager
sudo systemctl disable --now fox-optimiser-sync.timer
```
The installer is repeatable when the wrapper or service configuration changes.


### Historical FoxCloud daily inverter reports

The same daily sync wrapper also attempts to retrieve monthly reports for
the configured FoxESS Cloud integration. A full refresh recovers report
dates since installation; the scheduled refresh revisits the recent 21 days.
Existing Home Assistant config entry credentials stream privately between the
local containers and are accepted only for a single unambiguous configured
FoxESS device on the fixed UK/global HTTPS origin. The only FoxCloud request
is the read-only report query `/op/v0/device/report/query` (POST is the API's
query transport, not a settings change). No credentials, serial numbers or
response bodies are sent to the dashboard/logs. The query structure and
authentication convention are documented by the integration's public
[report client](https://github.com/macxq/foxess-ha/blob/main/custom_components/foxess/api.py).

The importer validates the variable, kWh unit, month shape and finite
nonnegative data. Null values remain missing and the unfinished current day
is excluded; explicit zeros are provider-reported zeros, not proof of sensor
availability. The rows are stored separately by report date and metric;
repeated retrieval safely updates the same keys and missing values do not
delete past records. An independent FoxCloud failure does not fail an
otherwise successful Octopus refresh. The dashboard displays the FoxCloud
charge, discharge, load, PV report and inverter totals with coverage by
month and since installation. Date comparisons assume the plant reports
UK calendar dates and use complete Octopus civil days, including DST.
Meter discrepancies are displayed, not forced to reconcile.

The FoxESS integration can calculate a solar figure from the other energy
flows; this is not an independently measured PV total. The raw PV report may
also be unsupported on a device, so a reported zero is not proof of zero
solar. Charge minus discharge includes change in stored energy; it is NOT
a verified conversion loss. Battery origin of exports, physical EV
allocation, tariff-aligned storage cost and verified savings still require
additional evidence. No daily report is promoted to those quantities.


### Timestamped inverter samples and estimated diagnostics

The optional FoxCloud sync now also calls the fixed read-only
`/op/v0/device/history/query` endpoint for timestamped power and state-of-charge
samples. Full sync works newest-first back to installation (one request per
civil day, splitting a 25-hour DST day, with short pacing). The timer revisits
the last three completed days every run and up to six additional incomplete civil dates in the last 21 days, rotating least-recently-attempted gaps first. Completeness checks both charge and discharge coverage per half-hour, including adjacent boundary samples. The dashboard lists recent Fox, meter and pricing gaps separately. Three consecutive unavailable dates stop
the sample retrieval; a full sync can be rerun. The protocol and response shape
are independently described by the public
[FoxESS-Cloud history client](https://github.com/TonyM1958/FoxESS-Cloud/blob/main/src/foxesscloud/openapi.py).
Only explicitly selected metrics are requested, using existing local credentials.
No arbitrary query, settings endpoint, authentication material in logs, or
battery controls. Raw timestamped samples are retained locally; only diagnostic
daily aggregates are provided to the authenticated dashboard.

Timestamps with offsets are converted to UTC. Naive plant times assume UK
local time; the ambiguous/repeated and nonexistent DST hour is rejected
rather than silently guessing. No gap longer than 450 seconds is bridged;
power integration uses trapezoids between adjacent valid samples. Sampled
daily energy subtotals require 95% temporal coverage per channel. Reported
daily energy and estimated sample integrals are separate. Meter 2 power
remains signed and is not assigned to solar automatically.

A nominal 10 kWh capacity is used ONLY to estimate the difference between
reported charge minus discharge and the change in stored energy from SoC
samples within ten minutes of each civil-day boundary. This is an approximate,
possibly signed imbalance, not verified conversion loss. The actual usable
capacity and meter boundaries are not established. The dashboard also
displays actual total meter export/revenue on half-hours with at least 95%
observed battery-discharge sample coverage and at least 0.02 kWh estimated
discharge; it is an overlap diagnostic, not evidence that the export came
from the battery or incremental profit. Do not add this revenue to the
existing actual export ledger or put it in payback.

### Conditional historical battery-benefit demonstration

The amber panel in the local financial dashboard consumes the retained
timestamped sample database directly (no additional cloud requests, no
writes). It aligns charge/discharge sample integrals, actual utility meter
import/export, dated export prices and reconciled supplier import-cost
estimates by UTC half-hour. Up to 5% temporal sample gaps are allowed;
observed energy is not inflated to fill the uncovered seconds. Coverage and
partial-day subtotals are displayed, with no extrapolation to the missing
early installation dates.

This is deliberately a separate **conditional calculation**, not verified
battery savings. It treats FoxCloud power as AC-equivalent and assigns
charging up to meter import to grid charging; the remainder is assumed
otherwise exportable solar. It assigns discharge up to metered export to
battery export and the remainder to site-load offset. This cannot establish
physical solar origin, concurrent solar export, actual conversion loss,
or forced-export incremental profit. Any supplier EV-billed interval is
excluded from household benefit, but absence of an EV billing category
does not prove absence of physical EV charging. Household avoided cost uses the dated low tariff only during 23:30–05:30 London time or active Ohme Smart charging; otherwise use the dated standard tariff. Actual charging costs use the observed weighted Home rate. Unconfirmed assumptions are labelled.

Net = conditional household import avoided + attributed export receipts
− grid charge cost − assumed solar export opportunity. All four components
are evaluated at their own interval prices, not a daily peak price.
Negative tariffs and results are kept. Uplift over 12p is contained in
attributed receipts, not added again. A second scenario sets all household
benefit to zero while retaining charging debits. It is not an uncertainty
bound. Standing and known Charge Pack rewards remain accounted for in
the actual bill ledger only, including past rewards after tariff changes.
The conditional model charges costs on entry and benefits on delivery,
without a valued opening or closing inventory, validated solar/EV flows,
instantaneous export feasibility or wear. Results over partial intervals
can omit costs or benefits; they must not be merged into verified recovery.
No forecast or verified £4,800 recovery is produced from this data source.

### Combined £4,800 investment recovery (new headline P&L)

The local authenticated accounting response now includes `investmentRecovery`,
a read-only historical system ledger, with quality marker `recorded_system_recovery`. It contains calculated allocations, not forecast values. It uses the 23:30-to-23:30 London
accounting day (including DST), from 5 October 2026. The calendar, day
breakdown and tracker consume the same daily records; the actual meter
cash ledger and older, strict verified battery-only ledger remain separate.

Recovery = calculated battery-to-house energy at applicable Home import
prices + all priced Octopus meter export receipts + posted Charge Pack rewards + posted redeemed Octopoints − calculated cost of grid
energy charged to the battery. Direct solar-to-house is kept separate.
Buying 5 kWh at 3.3p/kWh and discharging 5 kWh to the house against
22.19p/kWh gives £0.9445 before export and additional charging losses.

Household avoided cost uses the dated Home low tariff only from 23:30–05:30 London time or an active, dated Ohme Dynamic/Smart charging half-hour. Otherwise use the dated standard tariff, even when Home import is zero. Max Charge never grants additional cheap periods. Fresh active charger power/status and fresh explicit mode are required; undated schedules, plug-in, unknown mode and stale observations cannot create cheap periods. Conflicting observed Max Charge takes precedence. Unconfirmed historical daytime peak assumptions and missing selected-band prices are labelled. Actual grid charging costs continue to use observed supplier Home costs. The daily breakdown splits household battery energy and avoided cost by peak/cheap band.
Any supplier EV-billed or positively observed charger-power half-hour
is excluded from household benefit. Missing/stale Ohme records cannot
prove EV absence. Grid charging is allocated up to Home-billed import.
Export is independently counted once from Octopus, including export-only
intervals. Battery versus other export attribution is an estimate, not
required for the total. External negative meter 2 is a candidate for
third-party solar only when sample energy approximately reconciles.
Partial periods can omit charging costs or benefits; report coverage
and do not extrapolate. Posted, reconciled Charge Pack rewards and redeemed Octopoints count once in the combined recovery ledger on the provider posting date, even when energy readings are unavailable. Standing charges remain in the separate actual bill ledger. No future rewards are projected. Opening and closing inventory and physical losses
are not verified. No verified payback forecast.

### Ohme live simulation guard

The read-only monitor samples Ohme status, charge mode and power every
60 seconds. The dashboard refreshes local readings every 30 seconds. An
observed Smart Charge with fresh status and power timestamps latches
the current dated half-hour until its end, even if the car stops or is
unplugged. This is a protective simulation hold, not proof of a cheap
supplier tariff. A reported Max Charge or six hours of sampled smart
charging prevents the candidate low-rate label. Sampled charging seconds
over the preceding 24 hours are reported separately from unclassified
time; missing observations are never filled or taken as idle. This
cannot establish the actual supplier allowance.

Time-only Ohme schedules are displayed as conditional, replaced on
refresh, and never converted into dated supplier dispatches. The
planner is recalculated when the guard or schedule changes, including
when the schedule becomes stale. Fresh unplugged/zero-power evidence
permits normal planning except in the protected half-hour; otherwise
the simulation conservatively holds the battery and blocks forced
export and grid top-up while EV timing or headroom is unknown. A
supplier-confirmed simulated cheap slot can use mains for household
demand and top up within safe headroom. No financial records are
changed by these observations. The standalone public simulation is
unchanged. No device command, settings change or VPP override is
implemented.


### Historical household consumption learning (Planning)

The local dashboard describes up to 42 completed, non-holiday UK calendar days in 48
clock-time bins, separately for weekdays and weekends. It integrates covered
Fox load/charge/discharge/external-meter samples and requires aligned Octopus
import/export and supplier categories that reconcile with import. Third-party
AC solar is represented by the signed external meter; missing or inconsistent
solar and energy balances are excluded. No unsupported native PV zero is
substituted. Positive EV-billed import or observed Ohme charging excludes the
whole interval. Zero EV-billed import alone is provisional, not evidence that
battery-to-EV energy is impossible. Sustained fresh unplugged/near-zero Ohme
observations are counted separately. Median kWh per slot needs at least five
weekday or three weekend observations. Missing bins are not filled; UK clock
change days are excluded to avoid duplicate clock slots.

The profile is descriptive, read-only, cached for five minutes alongside
diagnostics, and contains counts rather than raw snapshots. It neither
forecasts demand nor operates any hardware. Financial recovery calculations
are unchanged. Forecasts require later validation.

#### Historical accuracy check

The retained seven most recent completed calendar days form a fixed holdout
within the 42-day window. Each half-hour median is learned only from the earlier
days and must meet the same weekday/weekend sample thresholds. Compare against
eligible observed load on exactly the same slots, using a flat median for each
day type as a simple baseline. Report mean absolute error in kWh per compared
half-hour, signed bias, and compared-energy absolute error percentage (sum
absolute errors / sum recorded energy, unavailable when zero). Do not
extrapolate partial days. These historical replay results remain provisional
when Ohme evidence is absent; they do not grant permission for forecast-based
planning or hardware control.

The Ohme corroboration diagnostic counts why otherwise eligible slots are not
corroborated (no snapshots, missing/old state, not consistently unplugged or
observation gaps); these are not additional EV exclusions.

#### Longer household learning and holiday exclusions

Retained records are sampled for up to 365 completed UK calendar days from
installation. The dashboard also displays 7-, 42-, 90- and 365-day profiles,
with actual available dates and sample counts. Confirmed absence dates are
skipped when counting back to the desired window, within the 365-day limit.
A 365-day history does not imply a full year has yet been collected, or that
seasonal predictions are available. The 7-day period is descriptive only;
the longer windows use the same most recent seven completed calendar days
as a holdout, excluding confirmed holiday dates from both train and test.
Test coverage can differ across profiles, so do not rank accuracy on unequal
sample sets. Raw energy and finance records are unchanged.

The optional private local file /data/household_absences.json is a JSON array
of objects with "from" and "through" ISO dates (both inclusive, UK calendar
days). Only confirmed absence dates belong there. It is read by the local
monitor, not published or used to change hardware. Missing file means no
confirmed absences; malformed data pauses household learning without blocking
the finance ledger. Confirmations affect the entire history retrospectively
and future recorded dates in the configured ranges. Save changes locally,
then allow up to five minutes for refresh or restart the monitor. The system
does not yet offer a dashboard editor or operate an actual holiday mode.

Possible absence detection compares at least 36 eligible same-clock half-hours
to prior 90-day medians, with at least 14 prior dates having 36 usable slots
and the existing minimum samples per weekday/weekend slot. If the matched
energy is below 50% of baseline for three or more consecutive completed dates,
it flags the date range for review. Baseline is held fixed during each run;
missing data breaks a run. This heuristic is not proof of absence and never
automatically excludes records. Confirmed absences affect household learning
only; battery charging, metered export, credits, and all financial reports
continue to include those dates. Solar learning should include them too.

### Octoplus session observations

The read-only Home Assistant polling bridge displays reported Octoplus sessions and
Weekend Happy Hour token balance in the calendar. In Home Assistant, enable
**Octoplus Power Up Session Events** under Settings → Devices & services →
Octopus Energy → Entities (disabled by default). Power Down events are read
when present. Explicit joined events are marked joined; available events are
not booked; the generic Power Up events list is marked booking unconfirmed.
Capacity and token cost are shown when present. Ended joined/reported events
are retained in a separate account-scoped local SQLite table; expired offers
are omitted. Supplier observations do not alter manual selections, logged
electricity prices, financial credits or optimisation forecasts. No service
calls, token spending, opt-ins or inverter commands are sent.

The six-hour sampled allowance tracks EV Smart Charge duration only, including
overnight EV charging. It never reduces the household/home battery's regular
23:30–05:30 UK cheap-rate window, even if the EV used six hours in daytime.
Cheap tariff eligibility is separate from safe physical charging headroom.
