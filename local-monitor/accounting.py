"""Dated Octopus meter records. No inferred device splits or battery savings."""
from datetime import datetime
import math
import json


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
    db.execute('CREATE TABLE IF NOT EXISTS bill_credits (id TEXT PRIMARY KEY, day TEXT NOT NULL, kind TEXT NOT NULL, amount REAL NOT NULL)')
    db.execute('CREATE TABLE IF NOT EXISTS kraken_import_estimates (start REAL PRIMARY KEY,end REAL,energy REAL,home_low_kwh REAL,home_low_gbp REAL,home_standard_kwh REAL,home_standard_gbp REAL,ev_low_kwh REAL,ev_low_gbp REAL,ev_standard_kwh REAL,ev_standard_gbp REAL,standing_gbp REAL,retrieved_at REAL)')
    db.execute('CREATE TABLE IF NOT EXISTS kraken_reward_credits (id TEXT PRIMARY KEY,day TEXT NOT NULL,pence INTEGER NOT NULL,active INTEGER NOT NULL)')
    db.execute('CREATE TABLE IF NOT EXISTS kraken_account_credits (id TEXT PRIMARY KEY,day TEXT NOT NULL,kind TEXT NOT NULL,pence INTEGER NOT NULL,status TEXT NOT NULL)')
    db.execute('CREATE TABLE IF NOT EXISTS bill_periods (id TEXT PRIMARY KEY,start_day TEXT NOT NULL,end_day TEXT NOT NULL,import_kwh REAL NOT NULL,import_gbp REAL NOT NULL,export_kwh REAL NOT NULL,export_gbp REAL NOT NULL,standing_gbp REAL NOT NULL)')
    db.execute('CREATE TABLE IF NOT EXISTS foxcloud_samples (time REAL NOT NULL,metric TEXT NOT NULL,value REAL NOT NULL,quality TEXT NOT NULL,retrieved_at REAL NOT NULL,PRIMARY KEY(metric,time))')
    db.execute('CREATE INDEX IF NOT EXISTS foxcloud_samples_time ON foxcloud_samples(time)')
    db.execute('CREATE TABLE IF NOT EXISTS foxcloud_sample_days (day TEXT PRIMARY KEY,summary TEXT NOT NULL,retrieved_at REAL NOT NULL)')
    db.execute('CREATE TABLE IF NOT EXISTS foxcloud_daily (day TEXT NOT NULL,metric TEXT NOT NULL,kwh REAL NOT NULL,retrieved_at REAL NOT NULL,PRIMARY KEY(day,metric))')
    db.execute('CREATE TABLE IF NOT EXISTS octopus_sync_status (id INTEGER PRIMARY KEY CHECK(id=1),state TEXT NOT NULL,mode TEXT NOT NULL,last_attempt REAL NOT NULL,last_success REAL,last_failure REAL)')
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
    # Financial history is retained for lifetime payback; only high-frequency
    # snapshots use the existing 400-day retention policy.


def read(db):
    streams, tariffs = {}, {}
    merged_by_direction = {}
    backfill = {}
    for direction, stream in [('import', 'gridImport'), ('export', 'gridExport')]:
        rows = db.execute('SELECT start,end,energy,rate FROM meter_intervals WHERE direction=? ORDER BY start', (direction,)).fetchall()
        merged = {s:(e,v,r) for s,e,v,r in rows}
        raw = db.execute('SELECT start,end,energy FROM raw_meter_intervals WHERE direction=? ORDER BY start',(direction,)).fetchall()
        export = db.execute('SELECT start,end,rate FROM historical_export_rates').fetchall() if direction=='export' else []
        provenance = {s:'provider_cost_batch' for s,e,v,r in rows}
        for s,e,v in raw:
            old = merged.get(s)
            rate = old[2] if old and old[0]==e and abs(old[1]-v)<1e-6 else None
            provenance[s] = 'provider_cost_batch' if rate is not None else None
            if rate is None and direction=='export':
                applicable = {r for a,b,r in export if a<=s and b>=e}
                if len(applicable)==1:
                    rate = next(iter(applicable))
                    provenance[s] = 'dated_export_agreement'
            merged[s] = (e,v,rate)
        merged_by_direction[direction] = merged
        streams[stream] = [dict(start=s*1000, end=e*1000, value=v, source='octopus', measured=True) for s,(e,v,r) in sorted(merged.items())]
        tariffs[direction] = [dict(start=s*1000, end=e*1000, pence=r*100, confirmed=True, provenance=provenance[s]) for s,(e,v,r) in sorted(merged.items()) if r is not None]
        backfill[direction] = dict(intervals=len(raw),start=raw[0][0]*1000 if raw else None,
                                   end=raw[-1][1]*1000 if raw else None,
                                   pricedIntervals=sum(1 for s,e,v in raw if merged[s][2] is not None))
    # Provider standing charges are separate from the 23:30 energy window.
    standing_charges = []
    summaries = []
    for start,end,standing in db.execute("SELECT start,end,standing FROM meter_batches WHERE direction='import' ORDER BY start"):
        if end <= start or start % 1800 or end % 1800:
            continue
        standing_charges.append(dict(start=start*1000,end=end*1000,gbp=standing))
        def complete(direction):
            records = [merged_by_direction[direction].get(s) for s in range(int(start),int(end),1800)]
            if any(r is None or r[2] is None or r[0] != start+(i+1)*1800 for i,r in enumerate(records)):
                return None
            return sum(r[1] for r in records),sum(r[1]*r[2] for r in records)
        incoming, outgoing = complete('import'),complete('export')
        if incoming is None or outgoing is None:
            continue
        energy_in,cost_in = incoming
        energy_out,cost_out = outgoing
        summaries.append(dict(start=start*1000,end=end*1000,importKwh=energy_in,exportKwh=energy_out,
                              importCost=cost_in,exportIncome=cost_out,standingCharge=standing,
                              pnl=cost_out-cost_in,netCostIncludingStanding=cost_in+standing-cost_out))
    from kraken_rewards import merge
    credits,pending_credits,credit_conflicts=merge(
        db.execute('SELECT day,kind,amount FROM bill_credits ORDER BY day,id'),
        db.execute("""SELECT day,kind,pence,status FROM kraken_account_credits
            UNION ALL SELECT day,'charge-pack',pence,'issued' FROM kraken_reward_credits
            WHERE active=1 AND id NOT IN (SELECT id FROM kraken_account_credits)"""))
    estimates=[]
    for s,e,v,hl,hlc,hs,hsc,el,elc,es,esc,standing,retrieved in db.execute(
        'SELECT * FROM kraken_import_estimates ORDER BY start'):
        meter=merged_by_direction['import'].get(s)
        # Recheck the measurement on every report; meter corrections can invalidate old estimates.
        if not meter or meter[0]!=e or abs(meter[1]-v)>1e-6:
            continue
        estimates.append(dict(start=s*1000,end=e*1000,kwh=v,homeLowKwh=hl,homeLowGbp=hlc,
                              homeStandardKwh=hs,homeStandardGbp=hsc,evLowKwh=el,evLowGbp=elc,
                              evStandardKwh=es,evStandardGbp=esc,standingGbp=standing,
                              gbp=hlc+hsc+elc+esc,provenance='kraken_supplier_estimate',confirmed=False,
                              retrievedAt=retrieved))
    statements=[dict(startDay=a,endDay=b,importKwh=ik,importGbp=ic,exportKwh=ek,exportGbp=ec,standingGbp=sc)
                for a,b,ik,ic,ek,ec,sc in db.execute('SELECT start_day,end_day,import_kwh,import_gbp,export_kwh,export_gbp,standing_gbp FROM bill_periods ORDER BY start_day')]
    sampled=[dict(day=d,summary=json.loads(s),retrievedAt=t) for d,s,t in db.execute('SELECT day,summary,retrieved_at FROM foxcloud_sample_days ORDER BY day')]
    foxcloud=[dict(day=d,metric=m,kwh=v,retrievedAt=t) for d,m,v,t in db.execute('SELECT day,metric,kwh,retrieved_at FROM foxcloud_daily ORDER BY day,metric')]
    sync=db.execute('SELECT state,mode,last_attempt,last_success,last_failure FROM octopus_sync_status WHERE id=1').fetchone()
    sync_status=dict(zip(('state','mode','lastAttempt','lastSuccess','lastFailure'),sync)) if sync else None
    return dict(streams=streams, tariffs=tariffs, providerDays=summaries, backfill=backfill,syncStatus=sync_status,
                standingCharges=standing_charges,billCredits=credits,pendingBillCredits=pending_credits,supplierEstimates=estimates,
                billPeriods=statements,creditConflicts=credit_conflicts,foxcloudDaily=foxcloud,foxcloudSampleDays=sampled)
