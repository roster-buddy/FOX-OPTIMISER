#!/usr/bin/env bash
# Run on HomeClaw. API credentials stream privately between the two local
# containers; never echo or store them. No battery/HA settings are touched.
set -euo pipefail
if [[ $# -gt 1 || ( $# -eq 1 && "$1" != "--recent" ) ]]; then
  echo 'Usage: bash local-monitor/sync_octopus.sh [--recent]' >&2
  exit 2
fi
sudo -v
credentials() {
  sudo docker exec homeassistant python -c 'import json; d=json.load(open("/config/.storage/core.config_entries")); c=next(e["data"] for e in d["data"]["entries"] if e.get("domain")=="octopus_energy" and e.get("data",{}).get("api_key")); print(json.dumps({"api_key":c["api_key"],"account_id":c["account_id"]}))'
}
echo 'Refreshing measured import/export history...'
credentials | sudo docker exec -i fox-optimiser-monitor python /app/local-monitor/backfill.py
echo 'Recovering supplier-calculated Home/EV cost estimates...'
credentials | sudo docker exec -i fox-optimiser-monitor python /app/local-monitor/kraken_costs.py "$@"
