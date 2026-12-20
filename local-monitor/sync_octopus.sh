#!/usr/bin/env bash
# Run on HomeClaw. Credentials stream privately between local containers.
# The installed root-owned copy is used for both timer and manual refresh.
set -euo pipefail
if [[ $# -gt 1 || ( $# -eq 1 && "$1" != "--recent" ) ]]; then
  echo 'Usage: bash local-monitor/sync_octopus.sh [--recent]' >&2
  exit 2
fi
if (( EUID != 0 )) && [[ -x /usr/local/sbin/fox-optimiser-sync ]]; then
  exec sudo /usr/local/sbin/fox-optimiser-sync "$@"
fi
if (( EUID == 0 )); then
  PATH=/usr/sbin:/usr/bin:/sbin:/bin:/usr/local/sbin:/usr/local/bin
  umask 077
  install -d -o root -g root -m 0700 /run/fox-optimiser-sync
  exec 9>/run/fox-optimiser-sync/lock
  if ! flock -n 9; then
    echo 'Octopus refresh already running; no second refresh started.'
    exit 0
  fi
  docker=(docker)
else
  sudo -v
  docker=(sudo docker)
fi
mode=full
if [[ $# -eq 1 ]]; then mode=recent; fi
status() {
  "${docker[@]}" exec fox-optimiser-monitor python /app/local-monitor/sync_status.py "$1" "$mode"
}
finish() {
  result=$?
  trap - EXIT
  if [[ $result -eq 0 ]]; then
    status success || exit 1
  else
    status failure || true
  fi
  exit "$result"
}
status start
trap finish EXIT
credentials() {
  "${docker[@]}" exec homeassistant python -c 'import json; d=json.load(open("/config/.storage/core.config_entries")); c=next(e["data"] for e in d["data"]["entries"] if e.get("domain")=="octopus_energy" and e.get("data",{}).get("api_key")); print(json.dumps({"api_key":c["api_key"],"account_id":c["account_id"]}))'
}
echo 'Refreshing measured import/export history...'
failed=0
if ! credentials | "${docker[@]}" exec -i fox-optimiser-monitor python /app/local-monitor/backfill.py; then
  echo "Octopus meter refresh failed; continuing other sources."
  failed=1
fi
echo 'Recovering supplier-calculated Home/EV cost estimates...'
if ! credentials | "${docker[@]}" exec -i fox-optimiser-monitor python /app/local-monitor/kraken_costs.py "$@"; then
  echo "Octopus supplier estimates failed; continuing FoxCloud."
  failed=1
fi

# Optional inverter report. This independent read must not turn a completed
# Octopus refresh into a failure if the FoxCloud account/report is unavailable.
foxcloud_credentials() {
  "${docker[@]}" exec homeassistant python -c 'import json,sys
try:
    entries=json.load(open("/config/.storage/core.config_entries"))["data"]["entries"]
    configs=[{**e.get("data",{}),**e.get("options",{})} for e in entries if e.get("domain")=="foxess"]
    configs=[c for c in configs if c.get("apiKey") and c.get("deviceSN")]
    if len(configs)!=1: raise ValueError("Expected one FoxESS device")
    c=configs[0]
    print(json.dumps({"apiKey":c["apiKey"],"deviceSN":c["deviceSN"],"api_domain":c.get("api_domain","https://www.foxesscloud.com")}))
except Exception:
    print("FoxCloud configuration unavailable or ambiguous; no credentials printed.",file=sys.stderr)
    sys.exit(1)'
}
echo 'Recovering inverter daily energy reports (read only)...'
if ! foxcloud_credentials | "${docker[@]}" exec -i fox-optimiser-monitor python /app/local-monitor/foxcloud_history.py "$@"; then
  echo 'FoxCloud report refresh unavailable; existing inverter and Octopus records retained.'
fi

# Time-resolved samples are optional and never block supplier accounting.
echo 'Recovering timestamped FoxCloud power and SoC samples (read only)...'
if ! foxcloud_credentials | "${docker[@]}" exec -i fox-optimiser-monitor python /app/local-monitor/foxcloud_samples.py "$@" --repair; then
  echo 'FoxCloud sample refresh unavailable; existing records retained.'
fi

exit "$failed"
