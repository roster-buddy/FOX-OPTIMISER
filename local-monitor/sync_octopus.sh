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
credentials | "${docker[@]}" exec -i fox-optimiser-monitor python /app/local-monitor/backfill.py
echo 'Recovering supplier-calculated Home/EV cost estimates...'
credentials | "${docker[@]}" exec -i fox-optimiser-monitor python /app/local-monitor/kraken_costs.py "$@"
