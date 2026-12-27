"""Read-only comparison of full and variable 05:30 targets."""
from collections import Counter
from datetime import datetime
from math import ceil, isfinite
import json
import sqlite3
import price_tail
import time

from adaptive_agile import CHARGE, calibration, evenings, hist, Pending, profile, simulate
from vpp_comparison import window, UK, DAY


def model(base,evening):
    def checked(soc):
        value=evening(soc)
        if not 0<value<=CHARGE:
            raise Pending('invalid evening rate')
        return value
    if not 0<base<=CHARGE:
        raise Pending('invalid base rate')
    return (CHARGE,base),checked


def choose(opening,forecast,prices,nights,battery):
    """Only assumed import prices, forecast net demand and published export rates."""
    if len(prices)!=36 or len(forecast)!=36 or not all(map(isfinite,prices+forecast)):
        raise Pending('forecast or price gap')
    rates,evening=battery
    rows=[dict(cheap=True,net=0,price=.033,agile=0)]*nights
    rows.extend(dict(cheap=False,net=d,price=.222,agile=p,ev=False)
                for d,p in zip(forecast,prices))
    costs={}
    for target in range(max(20,ceil(opening)),101):
        costs[target]=simulate(rows,opening,5,rates,forecast,True,evening,True,target)[0]
    # Prefer less overnight charging when costs agree to a millionth of a pound.
    pick=min(costs,key=lambda t:(round(costs[t],6),t))
    return pick,costs[100]-costs[pick]


def replay(rows,a,b,forecast,battery):
    prices=[r['agile'] for r in rows if not r['cheap']]
    target,_=choose(a,forecast,prices,len(rows)-len(prices),battery)
    rates,evening=battery
    def score(t):
        return simulate(rows,a,b,rates,forecast,True,evening,True,t)
    full=score(100)
    variable=full if target==100 else score(target)
    return target,full[0],variable[0],variable[1][-1][2]


def preview(history,now):
    day=datetime.fromtimestamp(now,UK).date()+DAY
    with sqlite3.connect('file:/data/solar_forecasts.sqlite3?mode=ro',uri=True) as store:
        row=store.execute('SELECT detail FROM demand_latest WHERE day=?',(str(day),)).fetchone()
    if not row:
        raise Pending('tomorrow demand missing')
    data=json.loads(row[0])
    if data['status']!='complete':
        raise Pending('incomplete demand')
    slots=window(day)
    peak=[t for t in slots if not hist.regular_cheap(t)]
    net={r['start']:r['loadKwh']-r['solarKwh'] for r in data['intervals']}
    forecast=[net[t] for t in peak]
    battery=model(*calibration(day,history))
    print(day,'solar issued',data['solarIssued'],'| assumed opening 5% and no EV')
    for name,prices in [('Fixed',[.12]*36),('Agile',None)]:
        if prices is None:
            actual=hist.agile_prices(peak,'E')
            if len(actual)!=36:
                missing=[datetime.fromtimestamp(t,UK).strftime('%H:%M') for t in peak if t not in actual]
                if price_tail.tail_only(peak,actual) and forecast[-1]>=0:
                    # Zero discretionary sale value for the unpriced slot only.
                    # No solar surplus here, so no unknown revenue is scored.
                    target,_=choose(5,forecast,[actual[t]/100 for t in peak[:-1]]+[0.],len(slots)-36,battery)
                    print('Provisional Agile 05:30 target %',target,'| 35/36 | 23:00 household only, no sale')
                    return
                raise Pending('Agile prices %d/36'%len(actual)+(' | missing UK '+', '.join(missing) if len(missing)<=6 else ''))
            prices=[actual[t]/100 for t in peak]
        target,gain=choose(5,forecast,prices,len(slots)-36,battery)
        print(name,'05:30 target %',target,'forecast gain vs full pence',round(gain*100,2))


def run(db,now):
    history=list(evenings(db,now))
    ready,excluded=hist.collect(db,now)
    usable=[x for x in ready if 5<=x[2]<=100 and 5<=x[3]<=100]
    excluded['SOC outside range']+=len(ready)-len(usable)
    prices=hist.historical_prices(usable)
    past,results=[],[]
    for day,rows,a,b,pack in usable:
        actual=[r['net'] for r in rows if not hist.regular_cheap(r['t'])]
        try:
            forecast=profile(past,day)
            hist.prepare(rows,prices)
            t,full,var,end_soc=replay(rows,a,b,forecast,model(*calibration(day,history)))
            vpp=sum(r['homeCost']-r['revenue'] for r in rows)-pack
            results.append((vpp,full,var,t,end_soc))
        except Pending as exc:
            excluded[str(exc)]+=1
        if len(actual)==36:
            past.append((day,actual))
    print('Historical net demand from prior profiles | assumes Agile E prices known')
    print('Target search 3.3p night / 22.2p peak | 95% charge | closing stock at refill cost')
    print('Discretionary battery sales only above loss-adjusted refill cost | 5% goal at 23:30')
    print('EV hold in replay | 3.5 kW average export cap only | no wear or control')
    print('Matched',len(results),'excluded',dict(excluded))
    if results:
        v,f,x,_,total_soc=map(sum,zip(*results))
        print('23:30 variable Agile | days at 5%',sum(r[4]<=5.000001 for r in results),
              '| average closing %',round(total_soc/len(results),2))
        print('05:30 targets % and counts',dict(sorted(Counter(r[3] for r in results).items())))
        print('Net GBP VPP incl Pack / full Agile / variable Agile',*[round(i,4) for i in (v,f,x)])
        print('Variable ahead of full / VPP GBP',round(f-x,4),round(v-x,4))
    try:
        preview(history,now)
    except (Pending,sqlite3.Error,OSError,ValueError,KeyError,TypeError) as exc:
        print('Preview pending',str(exc))


if __name__=='__main__':
    with sqlite3.connect('file:/data/readings.sqlite3?mode=ro',uri=True) as db:
        db.execute('BEGIN')
        run(db,time.time())
