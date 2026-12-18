"""Read-only counter reconciliation; never a verified device attribution."""
import json
import math
from datetime import datetime
from zoneinfo import ZoneInfo

KEYS = ('solar', 'load', 'charge', 'discharge', 'import', 'export')
LONDON = ZoneInfo('Europe/London')

def counters(payload):
    if not payload.get('connected'):
        return None
    readings = payload.get('readings', {})
    result = {}
    for key in KEYS:
        reading = readings.get(key + '_energy', {})
        value = reading.get('value')
        if (reading.get('unit') != 'kWh' or isinstance(value, bool)
                or not isinstance(value, (int, float))
                or not math.isfinite(value) or value < 0):
            return None
        result[key] = value
    return result

def reconcile(rows):
    """Return observed counter changes, not half-hourly energy estimates."""
    previous = None
    for timestamp, payload in rows:
        values = counters(json.loads(payload))
        day = datetime.fromtimestamp(timestamp, LONDON).date()
        if values is None:
            previous = None
            continue
        if previous is not None:
            start, prior_day, prior = previous
            if day == prior_day and 0 < timestamp - start <= 180:
                delta = {key: round(values[key] - prior[key], 9) for key in KEYS}
                if min(delta.values()) >= 0 and any(delta.values()):
                    residual = round(delta['solar'] + delta['import'] + delta['discharge']
                                     - delta['load'] - delta['charge'] - delta['export'], 9)
                    yield dict(observedFrom=start, observedTo=timestamp,
                               day=day.isoformat(), energy=delta,
                               balanceResidualKwh=residual,
                               quality='counter_change_only', measured=False)
        previous = timestamp, day, values

def read(db, since):
    return list(reconcile(db.execute(
        'SELECT time,payload FROM snapshots WHERE time >= ? ORDER BY time', (since,))))
