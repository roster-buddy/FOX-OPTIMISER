"""Read-only counter reconciliation; never a verified device attribution."""
import json
import math
from financial_adapter import london_date

KEYS = ('solar', 'load', 'charge', 'discharge', 'import', 'export')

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
        day = london_date(timestamp)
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



def observed_summary(rows):
    """Observed changes, not complete daily totals, and no origin assignment."""
    sums = {}
    previous_ev = None
    for ts, payload in rows:
        try:
            obj=json.loads(payload)
        except (ValueError,TypeError):
            continue
        day=london_date(ts).isoformat()
        item=sums.setdefault(day,dict(day=day,samples=0,first=ts,last=ts,
                                     changes=0,energy=None,balanceResidualKwh=None,
                                     evEstimatedKwh=None,evChanges=0))
        item['samples']+=1
        item['last']=ts
        r=obj.get('readings',{}).get('ev_energy_estimated',{})
        value=r.get('value')
        valid=(obj.get('connected') and r.get('unit')=='kWh' and
               isinstance(value,(float,int)) and not isinstance(value,bool) and math.isfinite(value) and value>=0)
        if valid and previous_ev and previous_ev[1]==day and 0<ts-previous_ev[0]<=180 and value>=previous_ev[2]:
            change=value-previous_ev[2]
            if change>0:
                item['evChanges']+=1
                item['evEstimatedKwh']=(item['evEstimatedKwh'] or 0)+change
        previous_ev=(ts,day,value) if valid else None
    return sums


def overview(db, since):
    query='SELECT time,payload FROM snapshots WHERE time >= ? ORDER BY time'
    sums=observed_summary(db.execute(query,(since,)))
    for change in reconcile(db.execute(query,(since,))):
        item=sums[change['day']]
        if item['energy'] is None:
            item['energy']={k:0.0 for k in KEYS}
        item['changes']+=1
        for key,value in change['energy'].items():
            item['energy'][key]+=value
        item['balanceResidualKwh']=(item['balanceResidualKwh'] or 0)+change['balanceResidualKwh']
    return dict(quality='counter_change_only',measured=False,
                note='Observed counter changes only; asynchronous cloud updates, resets and gaps mean these are not daily totals, verified losses, tariff-aligned data or device allocations.',
                days=list(reversed(list(sums.values()))))
