"""Historical sensitivity only. Replan from simulated 15:30 SOC."""
from collections import Counter
import sqlite3
import time

from adaptive_delivery import evenings, estimate
from forecast_replay import hist, Pending, profile, simulate

# Explicit assumption, independent of future site measurements.
CHARGE = hist.USABLE / 95 / .95


def calibration(day, history):
    prior = [row for d,row in history if (day-d).days >= 2]
    if len(prior)<10:
        raise Pending('fewer than ten prior evenings')
    base = estimate(prior,100,5,None)[0]/95
    def evening(soc):
        if soc<35:  # training requires a swing of at least 30 points
            return base
        return estimate(prior,soc,5,None)[1]/(soc-5)
    return base,evening


def compare(day, history, rows, opening, closing, forecast):
    base,evening=calibration(day,history)
    args = rows,opening,closing,(CHARGE,base),forecast,True
    reference,trace = simulate(*args)
    start = trace[19][2]
    if not 0<base<=CHARGE or not 0<evening(start)<=CHARGE:
        raise Pending('implausible delivery rate')
    # Both planners face the same simulated battery after 15:30.
    unchanged = simulate(*args,evening=evening)[0]
    revised = simulate(*args,evening=evening,adapt_plan=True)[0]
    return reference,unchanged,revised,start>=35


def run(db,now):
    history=list(evenings(db,now))
    ready,excluded=hist.collect(db,now)
    usable=sorted([x for x in ready if 5<=x[2]<=100 and 5<=x[3]<=100],key=lambda x:x[0])
    excluded['SOC outside range']+=len(ready)-len(usable)
    prices=hist.historical_prices(usable)
    past,results=[],[]
    misses=Counter()
    for day,rows,a,b,pack in usable:
        actual=[r['net'] for r in rows if not hist.regular_cheap(r['t'])]
        try:
            forecast=profile(past,day)
            hist.prepare(rows,prices)
            baseline,old,new,adapted=compare(day,history,rows,a,b,forecast)
            vpp=sum(r['homeCost']-r['revenue'] for r in rows)-pack
            results.append((vpp,baseline,old,new,adapted))
        except Pending as exc:
            misses[str(exc)]+=1
        if len(actual)==36:
            past.append((day,actual))
    print('Reconstructed Agile E vs VPP including posted Pack | no Pack on Agile')
    print('Earlier SOC data only for calibration | 15:30 simulated SOC to 5% target | no temperature')
    print('Full overnight charge at assumed 95% efficiency | closing stock valued at 3.3p/kWh refill')
    print('Assumes timely EV hold and known prices | 3.5 kW half-hour average cap only | no wear')
    print('Input exclusions',dict(excluded),'Replay exclusions',dict(misses))
    print('Matched days',len(results))
    if results:
        v,m,o,n,count=map(sum,zip(*results))
        print('Evenings eligible for adaptation',count)
        print('Net GBP VPP / median Agile / revised battery with old planner / adaptive Agile',
              *[round(x,4) for x in (v,m,o,n)])
        print('Adaptive ahead of VPP GBP',round(v-n,4))
        print('Planner gain on same simulated battery GBP',round(o-n,4))
        print('Adaptive ahead of VPP days',sum(v>n for v,_,_,n,_ in results))
    print('Model sensitivity only. No ledger or control changes.')


if __name__=='__main__':
    with sqlite3.connect('file:/data/readings.sqlite3?mode=ro',uri=True) as db:
        db.execute('BEGIN')
        run(db,time.time())
