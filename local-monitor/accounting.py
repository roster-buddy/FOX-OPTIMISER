"""Dated Octopus meter records. No inferred device splits or battery savings."""
from datetime import datetime
import math


def number(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def timestamp(value):
    if not isinstance(value, str):
        raise ValueError('Missing timestamp')
    dt = datetime.fromisoformat(value.replace('Z', '+00:00'))
    if dt.tzinfo is None:
        raise ValueError('Timezone required')
    return dt.timestamp()


def extract(attributes):
    """Validate a whole provider batch; a malformed batch never becomes zero."""
    charges = attributes.get('charges')
    if attributes.get('unit_of_measurement') != 'GBP' or not isinstance(charges, list) or not charges or len(charges) > 100:
        return None
    rows = []
    try:
        for charge in charges:
            start, end = timestamp(charge.get('start')), timestamp(charge.get('end'))
            energy, rate = charge.get('consumption'), charge.get('rate')
            if end-start != 1800 or start % 1800 or not number(energy) or energy < 0 or not number(rate):
                return None
            raw = charge.get('raw_cost')
            if not number(raw) or abs(raw-energy*rate) > 0.000002:
                return None
            rows.append(dict(start=start, end=end, energy=energy, rate=rate))
        rows.sort(key=lambda r: r['start'])
        if any(a['end'] != b['start'] for a, b in zip(rows, rows[1:])):
            return None
        # The provider's daily totals include standing charge. Never add it twice.
        standing = attributes.get('standing_charge')
        total = attributes.get('total_without_standing_charge')
        if not number(standing) or standing < 0 or not number(total):
            return None
        if abs(sum(r['energy']*r['rate'] for r in rows)-total) > 0.011:
            return None
        if abs(timestamp(attributes.get('last_reset'))-rows[0]['start']) > 0.001:
            return None
    except (ValueError, TypeError, AttributeError, OverflowError):
        return None
    return dict(rows=rows, standing=standing)


def initialize(db):
    db.execute('CREATE TABLE IF NOT EXISTS meter_intervals (direction TEXT, start REAL, end REAL, energy REAL, rate REAL, PRIMARY KEY(direction,start))')
    db.execute('CREATE TABLE IF NOT EXISTS meter_batches (direction TEXT, start REAL, end REAL, standing REAL, PRIMARY KEY(direction,start))')
    db.execute('CREATE TABLE IF NOT EXISTS raw_meter_intervals (direction TEXT, start REAL, end REAL, energy REAL, PRIMARY KEY(direction,start))')
    db.execute('CREATE TABLE IF NOT EXISTS historical_export_rates (start REAL, end REAL, rate REAL, PRIMARY KEY(start,end))')


def save(db, readings, now):
    for direction, key in [('import', 'previous_import_cost'), ('export', 'previous_export_income')]:
        batch = readings.get(key, {}).get('accounting')
        if not batch:
            continue
        rows = batch['rows']
        # Historical only; source dates, not the time the sensor last changed.
        if rows[-1]['end'] > now or rows[0]['start'] < now-400*86400:
            continue
        for row in rows:
            db.execute('INSERT OR REPLACE INTO meter_intervals VALUES (?,?,?,?,?)',
                       (direction, row['start'], row['end'], row['energy'], row['rate']))
        db.execute('INSERT OR REPLACE INTO meter_batches VALUES (?,?,?,?)',
                   (direction, rows[0]['start'], rows[-1]['end'], batch['standing']))
    db.execute('DELETE FROM meter_intervals WHERE end < ?', (now-400*86400,))
    db.execute('DELETE FROM meter_batches WHERE end < ?', (now-400*86400,))
    db.execute('DELETE FROM raw_meter_intervals WHERE end < ?', (now-400*86400,))
    db.execute('DELETE FROM historical_export_rates WHERE end < ?', (now-400*86400,))


def read(db):
    streams, tariffs = {}, {}
    backfill = {}
    for direction, stream in [('import', 'gridImport'), ('export', 'gridExport')]:
        rows = db.execute('SELECT start,end,energy,rate FROM meter_intervals WHERE direction=? ORDER BY start', (direction,)).fetchall()
        merged = {s:(e,v,r) for s,e,v,r in rows}
        raw = db.execute('SELECT start,end,energy FROM raw_meter_intervals WHERE direction=? ORDER BY start',(direction,)).fetchall()
        export = db.execute('SELECT start,end,rate FROM historical_export_rates').fetchall() if direction=='export' else []
        for s,e,v in raw:
            old = merged.get(s)
            rate = old[2] if old and old[0]==e and abs(old[1]-v)<1e-6 else None
            if rate is None and direction=='export':
                applicable = {r for a,b,r in export if a<=s and b>=e}
                if len(applicable)==1:
                    rate = next(iter(applicable))
            merged[s] = (e,v,rate)
        streams[stream] = [dict(start=s*1000, end=e*1000, value=v, source='octopus', measured=True) for s,(e,v,r) in sorted(merged.items())]
        tariffs[direction] = [dict(start=s*1000, end=e*1000, pence=r*100, confirmed=True) for s,(e,v,r) in sorted(merged.items()) if r is not None]
        backfill[direction] = dict(intervals=len(raw),start=raw[0][0]*1000 if raw else None,
                                   end=raw[-1][1]*1000 if raw else None,
                                   pricedIntervals=sum(1 for s,e,v in raw if merged[s][2] is not None))
    # Separate provider-day summaries explicitly retain midnight boundaries.
    summaries = []
    for start,end,standing in db.execute("SELECT start,end,standing FROM meter_batches WHERE direction='import' ORDER BY start"):
        out = db.execute("SELECT standing FROM meter_batches WHERE direction='export' AND start=? AND end=?", (start,end)).fetchone()
        if out is None:
            continue
        energy_in,cost_in = db.execute("SELECT SUM(energy),SUM(energy*rate) FROM meter_intervals WHERE direction='import' AND start>=? AND end<=?", (start,end)).fetchone()
        energy_out,cost_out = db.execute("SELECT SUM(energy),SUM(energy*rate) FROM meter_intervals WHERE direction='export' AND start>=? AND end<=?", (start,end)).fetchone()
        if cost_in is None or cost_out is None:
            continue
        summaries.append(dict(start=start*1000,end=end*1000,importKwh=energy_in,exportKwh=energy_out,
                              importCost=cost_in,exportIncome=cost_out,standingCharge=standing,
                              pnl=cost_out-cost_in,netCostIncludingStanding=cost_in+standing-cost_out))
    return dict(streams=streams, tariffs=tariffs, providerDays=summaries, backfill=backfill)
