"""Read-only historical review. No change to the recorded ledger or planner."""
from datetime import date, timedelta
from statistics import median
import sqlite3
import time

import accounting
import financial_adapter as finance
from battery_audit import block, meter, nearest
from export_demo import agile_prices
from foxcloud_samples import integrate
from investment_recovery import export_rate_gbp, report

DAY = timedelta(days=1)
NOMINAL = 10.24
USABLE = 9.72


def source(t, slots, incoming, exported):
    """Assign only when one candidate dominates and estimated site flows agree."""
    samples = [slots[k].get(t) for k in ('charge','discharge','meter2','load')]
    if incoming is None or any(not s or s[1] != 1800 for s in samples):
        return 'unknown'
    c,d,m,load = [s[0] for s in samples]
    if load <= 0 or m > .005 or min(c,d) < 0:
        return 'unknown'
    solar = max(0,-m)
    residual = solar+d+incoming-load-c-exported
    if abs(residual) > max(.05,.1*(load+c+exported)):
        return 'unknown'
    if solar <= .001 and d >= exported*.9:
        return 'battery'
    if d <= .001 and solar >= exported*.9 and solar > load:
        return 'solar'
    return 'unknown'


def compare(times, exports, prices, agile, pack):
    if not all(t in exports and t in prices and t in agile for t in times):
        return None
    fixed = sum(exports[t]*prices[t] for t in times)
    alternative = sum(exports[t]*agile[t]/100 for t in times)
    return fixed, pack, alternative, alternative-fixed-pack


def calibration(series, imp, exp, ends, residual):
    print('Reference kWh | nominal',NOMINAL,'usable',USABLE)
    for label,sign in [('Overnight charge',-1),('Afternoon discharge',1)]:
        ratios, paired, rejected = [], [], 0
        for end in ends:
            stop = end if sign==1 else end-18*3600
            start = end-8*3600 if sign==1 else finance.boundary(finance.london_date(end)-DAY)
            r = block(series,imp,exp,start,stop)
            if not r:
                continue
            swing = sign*(r['startPct']-r['endPct'])
            if swing<30 or r['charge' if sign==1 else 'discharge']>.1:
                continue
            energy = sign*r['siteNet']
            if (energy<=0 or abs(r['difference'])>max(.15,.1*energy)
                    or abs(r['octImport']-r['foxImport'])+abs(r['octExport']-r['foxExport'])>max(.15,.1*energy)):
                rejected += 1
                continue
            ratios.append(1000*energy/swing)
            a,b = nearest(residual,start),nearest(residual,stop)
            if a is not None and b is not None and max(a,b)<=NOMINAL*1.1 and sign*(a-b)>0:
                paired.append(1000*sign*(a-b)/swing)
        print(label,'| accepted',len(ratios),'| rejected for imbalance',rejected)
        for name,values in [('Site',ratios),('Fox residual energy',paired)]:
            print(name,'Wh per SOC point',round(median(values),2) if len(values)>=5 else 'pending','n',len(values))
    print('These estimates do not measure capacity or separate conversion losses.')


def review(db,now):
    h = accounting.read(db)
    ledger = report(db,h,now)
    rows = [r for r in ledger['days'] if r['expectedIntervals']]
    if not rows:
        print('No completed accounting days')
        return
    ends = [finance.boundary(date.fromisoformat(r['day'])) for r in rows]
    start = finance.boundary(date.fromisoformat(rows[0]['day'])-DAY)
    stop = ends[-1]
    series = {k:[] for k in ('soc','charge','discharge','load','meter2','import','export','residual')}
    for t,k,v in db.execute('SELECT time,metric,value FROM foxcloud_samples WHERE time BETWEEN ? AND ? ORDER BY time',
                            (start-450,stop+450)):
        if k in series and accounting.number(v):
            series[k].append((t,v))
    residual = series.pop('residual')
    imp,exp = [meter(h['streams'][k]) for k in ('gridImport','gridExport')]
    calibration(series,imp,exp,ends,residual)
    slots = {k:integrate(series[k],start,stop,slots=True)[2] for k in ('charge','discharge','load','meter2')}
    outgoing = finance.index(h['streams']['gridExport'])
    tariffs = finance.index(h['tariffs']['export'])
    prices = {}
    split = dict(battery=0.,solar=0.,unknown=0.)
    for r,end in zip(rows,ends):
        daily = dict.fromkeys(split,0.)
        for t in range(end-r['expectedIntervals']*1800,end,1800):
            rate = export_rate_gbp(t,outgoing.get(t),tariffs.get(t))
            if rate is None or t not in exp:
                continue
            prices[t] = rate
            if exp[t]>0:
                key = source(t,slots,imp.get(t),exp[t])
                daily[key] += exp[t]*rate
                split[key] += exp[t]*rate
        if r['day']=='2026-12-22':
            print('22 Dec export GBP', {k:round(v,4) for k,v in daily.items()})
            if r['recoveryGbp'] is not None:
                print('22 Dec recorded / excluding solar / excluding solar and unknown GBP',
                      *[round(r['recoveryGbp']-debit,4) for debit in
                        (0,daily['solar'],daily['solar']+daily['unknown'])])
    life=ledger['lifetime']
    print('Priced export GBP', {k:round(v,4) for k,v in split.items()})
    if abs(sum(split.values())-life['exportGbp'])<.00001:
        print('Recorded GBP',round(life['recoveryGbp'],2),'| excluding likely direct solar',round(life['recoveryGbp']-split['solar'],2),
              '| also excluding unknown',round(life['recoveryGbp']-split['solar']-split['unknown'],2))
    else:
        print('Export mismatch. Recovery scenarios withheld.')
    print('Partial scenarios only. Existing home savings and charging allocations unchanged.')
    print('Fully matched days',life['completeDays'],'| unpriced export kWh',round(life['unpricedExportKwh'],3))
    print('Days with uncertain rates',sum(bool(r['uncertainRateIntervals']) for r in rows),
          '| incomplete battery matches',sum(r['matchedIntervals']!=r['expectedIntervals'] for r in rows))
    # Fetch only public dates and region. Close the read transaction before network I/O.
    db.rollback()
    agile = {}
    for right in range(stop,start,-672*1800):
        t=max(start,right-672*1800)
        try:
            batch = range(t,right,1800)
            agile.update(agile_prices(batch,'E'))
        except (OSError,ValueError,KeyError,TypeError):
            print('Agile prices unavailable from',finance.london_date(t))
            break
    results = []
    for r,end in zip(rows,ends):
        times = range(end-r['expectedIntervals']*1800,end,1800)
        result = compare(times,exp,prices,agile,r['chargePackRewardGbp'])
        if result is not None:
            results.append(result)
            if r['day']=='2026-12-22':
                print('22 Dec fixed / pack posted / Agile E / difference GBP',*[round(x,4) for x in result])
    print('Same exports, unchanged imports. Historical prices only. No dispatch simulation.')
    print('Complete export and price days',len(results),'of',len(rows))
    if results:
        print('Matched fixed / pack posted / Agile E / difference GBP',*[round(sum(x),2) for x in zip(*results)])
        print('Posted Pack GBP outside comparison',round(life['chargePackRewardGbp']-sum(x[1] for x in results),2))


if __name__=='__main__':
    with sqlite3.connect('file:/data/readings.sqlite3?mode=ro',uri=True) as db:
        db.execute('BEGIN')
        review(db,time.time())
