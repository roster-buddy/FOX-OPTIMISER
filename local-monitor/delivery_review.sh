#!/bin/bash
# Only timestamp and numeric battery temperature leave the HA container.
set -euo pipefail
docker exec -i homeassistant python - <<'PY' | docker exec -i fox-optimiser-monitor python /app/local-monitor/adaptive_delivery.py --temperatures
import json, sqlite3, math
db=sqlite3.connect('file:/config/home-assistant_v2.db?mode=ro',uri=True)
rows=[]
for t,v,attrs in db.execute("""
SELECT s.last_updated_ts,s.state,a.shared_attrs FROM states s
JOIN states_meta m ON m.metadata_id=s.metadata_id
JOIN state_attributes a ON a.attributes_id=s.attributes_id
WHERE m.entity_id='sensor.foxess_bat_temperature'
AND s.last_updated_ts IS NOT NULL"""):
    try:
        if json.loads(attrs).get('unit_of_measurement')=='°C' and math.isfinite(float(v)):
            rows.append([t,float(v)])
    except (TypeError,ValueError):
        continue
print(json.dumps(rows))
PY
