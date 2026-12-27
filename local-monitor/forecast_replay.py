"""Read-only comparison. Reconstructed policies and saved previews stay separate."""
from collections import Counter
from datetime import date, datetime, timedelta
import json
from pathlib import Path
import sqlite3
from statistics import median
import time

import historical_comparison as hist
from vpp_comparison import Pending, UK, window, replay


def profile(past, day):
    # Leave a full day for meter reporting. Historical data can still be revised.
    eligible = [v for d,v in past if 2 <= (day-d).days <= 42]
    if len(eligible)<7:
        raise Pending('fewer than seven prior profiles')
    return [median(col) for col in zip(*eligible)]


REFILL = .033  # GBP per imported kWh


def sales(start, forecast, prices, soc, rates):
    # Forecast the energy left after home demand, then use only spare energy.
    charge, discharge = rates
    slack, offers = [], {}
    for j in range(start,len(forecast)):
        demand = forecast[j]
        floor = 20 if j<27 else 5
        if demand<0:
            soc = min(100,soc+min(-demand,hist.POWER)/charge)
        else:
            soc -= demand/discharge
        slack.append(soc-floor)
    for j in sorted(range(start,len(forecast)),key=lambda j:prices[j],reverse=True):
        if prices[j]<=REFILL*charge/discharge+1e-12 or forecast[j]<0:
            continue
        available = min(slack[j-start:])*discharge
        amount = min(hist.CAP,available,hist.POWER-forecast[j])
        if amount>0:
            offers[j] = amount
            for k in range(j-start,len(slack)):
                slack[k] -= amount/discharge
    return offers


def simulate(rows, opening, closing, rates, forecast, rolling, evening=None, adapt_plan=False, target=100):
    charge, discharge = rates
    night = [r for r in rows if r['cheap']]
    peak = [r for r in rows if not r['cheap']]
    if len(peak)!=36 or len(forecast)!=36 or not night:
        raise Pending('unexpected window')
    # Identical overnight policy for both forecasts, no future SOC input.
    if not max(20,opening)<=target<=100:
        raise Pending('invalid morning target')
    add = (target-opening)*charge/len(night)
    if add>hist.POWER:
        raise Pending('overnight charge infeasible')
    cost = sum(hist.cost(max(-hist.CAP,r['net']+add),r['price'],r['agile']) for r in night)
    soc = float(target)
    prices = [r['agile'] for r in peak]
    offers = sales(0,forecast,prices,soc,rates)
    trace = []
    for j,r in enumerate(peak):
        if j==20 and evening is not None:  # 15:30 UK, before this slot
            discharge = evening(soc)
            if adapt_plan:
                rates = (charge, discharge)
        if rolling and j:
            offers = sales(j,forecast,prices,soc,rates)
        planned = offers.get(j,0.)
        # A revised delivery rate can invalidate even a frozen sale.
        if prices[j]<=REFILL*charge/discharge+1e-12:
            planned = 0.
        # Actual EV evidence is an ideal contemporaneous interlock, never a forecast.
        net = r['net']
        if net<0:
            stored = min(-net,hist.POWER,(100-soc)*charge)
            net += stored
            soc += stored/charge
        elif not r['ev']:
            floor = 20 if j<27 else 5
            delivered = min(net+planned,hist.POWER,max(0,soc-floor)*discharge)
            soc -= delivered/discharge
            net -= delivered
        net = max(-hist.CAP,net)
        cost += hist.cost(net,r['price'],r['agile'])
        trace.append((planned,net,soc))
    # Common inventory valuation at 3.3p replacement price, scoring only.
    return cost+(closing-soc)*charge*REFILL,trace


def archived(store,day,rows,opening,closing,pack):
    key = str(day)
    times = window(day)
    record = store.execute("SELECT saved,plan FROM strategy_history WHERE day=? AND stage='final'",(key,)).fetchone()
    if not record:
        raise Pending('no archived final')
    saved, raw = record
    plan = json.loads(raw)
    if plan['day']!=key or not datetime.fromisoformat(plan['issued']).timestamp()<=datetime.fromisoformat(saved).timestamp()<times.start:
        raise Pending('invalid archive time')
    dynamic = {}
    if store.execute("SELECT 1 FROM sqlite_master WHERE name='dynamic_inputs'").fetchone():
        for t,detail in store.execute('SELECT start,detail FROM dynamic_inputs WHERE start>=? AND start<?',(times.start,times.stop)):
            value = json.loads(detail)
            if datetime.fromisoformat(value['solarIssued']).timestamp()<=value['asOf']<t:
                dynamic[t]=value
    # Original preview used a 10 kWh scale. Replay both with identical EV protection.
    plan['blocked'] = sorted(set(plan['blocked'])|{r['t'] for r in rows if r['ev']})
    for r in rows:
        if r['ev'] and r['t'] in dynamic and dynamic[r['t']]['rows']:
            dynamic[r['t']]['rows'][0][2] = True
    args = (rows,opening/10,closing/10,plan,'agile',pack)
    return [replay(*args,dynamic=x)['deltaAfterPostedPackGbp'] for x in (None,dynamic)]


def run(db,store,now):
    print('Fox residual samples | count, min, max kWh',db.execute(
        "SELECT COUNT(*),MIN(value),MAX(value) FROM foxcloud_samples WHERE metric='residual'").fetchone())
    print('Latest HA residual value / unit')
    snap = db.execute('SELECT payload FROM snapshots ORDER BY time DESC LIMIT 1').fetchone()
    reading = json.loads(snap[0])['readings'].get('battery_residual_energy',{}) if snap else {}
    print(reading.get('value'),reading.get('unit'))
    ready, skipped = hist.collect(db,now)
    usable = []
    for item in ready:
        day,rows,a,b,pack = item
        if not (5<=a<=100 and 5<=b<=100):
            print('Excluded',day,'opening / closing %',a,b)
            skipped['SOC outside 5–100%']+=1
        else:
            usable.append(item)
    print('Input exclusions',dict(skipped))
    print('ARCHIVED | original 10 kWh preview, stock adjusted, common EV hold')
    if store and store.execute("SELECT 1 FROM sqlite_master WHERE name='strategy_history'").fetchone():
        finals = [d for d, in store.execute("SELECT day FROM strategy_history WHERE stage='final' ORDER BY day")]
        print('Final plans',len(finals),'| first / latest',finals[:1],finals[-1:])
        pending, scored = Counter(), []
        for item in usable:
            if str(item[0]) in finals:
                try:
                    scored.append(archived(store,*item))
                except Pending as exc:
                    pending[str(exc)]+=1
        print('Paired days',len(scored),'| unavailable',dict(pending))
        if scored:
            frozen,rolling=map(sum,zip(*scored))
            print('GBP ahead of VPP | frozen / rolling / rolling gain',round(frozen,3),round(rolling,3),round(rolling-frozen,3))
    else:
        print('No final archive available')
    print('RECONSTRUCTED | prior-day medians, assumes Agile E rates known by 23:00')
    print('Full overnight charge, EV hold assumed timely, 3.5 kW average export cap, no wear cost.')
    print('Closing energy valued at 3.3p refill. Lower net GBP is better.')
    prices = hist.historical_prices(usable)
    past,errors,miss = [],[],Counter()
    totals = {key:[] for key in hist.MODELS}
    for day,rows,a,b,pack in usable:
        actual = [r['net'] for r in rows if not hist.regular_cheap(r['t'])]
        try:
            forecast = profile(past,day)
            hist.prepare(rows,prices)
            recorded = sum(r['homeCost']-r['revenue'] for r in rows)-pack
            results = {}
            for label,rates in hist.MODELS.items():
                frozen,rolling,perfect = [simulate(rows,a,b,rates,f,d)[0] for f,d in
                                           [(forecast,False),(forecast,True),(actual,True)]]
                results[label]=(recorded,frozen,rolling,perfect)
            for label,v in results.items():
                totals[label].append(v)
            errors.append(sum(abs(x-y) for x,y in zip(forecast,actual))/36)
        except Pending as exc:
            miss[str(exc)]+=1
        if len(actual)==36:
            past.append((day,actual))
    print('Matched days',len(errors),'| excluded',dict(miss))
    if errors:
        print('Mean absolute net demand error kWh per half-hour',round(sum(errors)/len(errors),3))
        for label,values in totals.items():
            v,f,r,p=map(sum,zip(*values))
            print(label)
            print('VPP / frozen Agile / SOC replanning / same rule with perfect demand GBP',*[round(x,3) for x in (v,f,r,p)])
            print('Replanning gain / ahead of VPP / perfect demand gain GBP',*[round(x,3) for x in (f-r,v-r,r-p)])


if __name__=='__main__':
    path=Path('/data/solar_forecasts.sqlite3')
    archive=sqlite3.connect(path.as_uri()+'?mode=ro',uri=True) if path.is_file() else None
    try:
        with sqlite3.connect('file:/data/readings.sqlite3?mode=ro',uri=True) as db:
            db.execute('BEGIN')
            run(db,archive,time.time())
    finally:
        if archive:
            archive.close()
