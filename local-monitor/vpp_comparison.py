"""Frozen forecasts and conditional replay. No device writes or ledger credits."""
import json
import math
import sqlite3
import time
from datetime import date, datetime, timedelta

import accounting
import financial_adapter as finance
from battery_demo import reconciled_import, rate_weights
from foxcloud_samples import integrate
from household_learning import zero_flow_slots
from investment_recovery import covered, export_rate_gbp
from overnight_target import CAPACITY, EFFICIENCY, MINIMUM, RESERVE
from tariff_policy import observed_charging_slots, regular_cheap
from solar_report import UK

DAY = timedelta(days=1)


def window(day):
    return range(finance.boundary(day-DAY), finance.boundary(day), 1800)


def freeze(store, plan, now):
    local = now.astimezone(UK)
    key = plan['day']
    day = date.fromisoformat(key)
    issued = datetime.fromisoformat(plan['issued']).astimezone(UK)
    if (day != local.date()+DAY or issued.date() != local.date()
            or issued.hour != local.hour or issued > local
            or local.timestamp() >= window(day).start):
        return
    stage = {19:'initial',22:'revised',23:'final'}.get(local.hour)
    if not stage:
        return
    with store:
        store.execute("""CREATE TABLE IF NOT EXISTS strategy_history(
            day TEXT, stage TEXT, saved TEXT, plan TEXT, PRIMARY KEY(day,stage))""")
        cur = store.execute('INSERT OR IGNORE INTO strategy_history VALUES (?,?,?,?)',
                            (key,stage,local.isoformat(),json.dumps(plan,allow_nan=False)))
    print('Strategy',stage,key,'saved' if cur.rowcount else 'already frozen')


class Pending(Exception):
    pass


def soc(db, t):
    row = db.execute("""SELECT value FROM foxcloud_samples WHERE metric='soc'
        AND time BETWEEN ? AND ? ORDER BY abs(time-?) LIMIT 1""",(t-300,t+300,t)).fetchone()
    if not row or not 0 <= row[0] <= 100:
        raise Pending('boundary SOC missing')
    return CAPACITY*row[0]/100


def observations(db, history, times, evidence):
    imp, exp = [finance.index(history['streams'][k]) for k in ('gridImport','gridExport')]
    tariff = finance.index(history['tariffs']['export'])
    estimates = finance.index(history['supplierEstimates'])
    rates = rate_weights(estimates)
    samples, quiet = {}, []
    for metric in ('load','charge','discharge'):
        pts = db.execute("""SELECT time,value FROM foxcloud_samples
            WHERE metric=? AND time BETWEEN ? AND ? ORDER BY time""",
            (metric,times.start-450,times.stop+450)).fetchall()
        quiet.append(zero_flow_slots(pts,times.start,times.stop))
        samples[metric] = integrate(pts,times.start,times.stop,slots=True)[2]
    if set.intersection(*quiet):
        raise Pending('suspected inverter outage')
    active, smart, maximum = evidence
    rows = []
    for t in times:
        incoming, outgoing, supplier = imp.get(t),exp.get(t),estimates.get(t)
        if not all(r and r['start']==t*1000 and r['end']==(t+1800)*1000
                   for r in (incoming,outgoing,supplier)):
            raise Pending('Octopus interval missing')
        split = reconciled_import(incoming,supplier)
        rate = export_rate_gbp(t,outgoing,tariff.get(t))
        if split is None or rate is None:
            raise Pending('unreconciled meter or export price')
        home, ev = split
        charge, discharge = [samples[k].get(t) for k in ('charge','discharge')]
        if not (covered(charge) and covered(discharge)):
            raise Pending('incomplete Fox samples')
        cost = supplier['homeLowGbp']+supplier['homeStandardGbp']
        cheap = regular_cheap(t) or (t in smart and t not in maximum)
        price = cost/home if home else rates.get((finance.london_date(t).isoformat(),
                                                 'Low' if cheap else 'Standard'))
        # Infer site demand less PV from the meter and observed battery flows.
        # EV-billed import and its cost stay outside both sides.
        rows.append(dict(t=t, net=home-outgoing['value']+discharge[0]-charge[0],
                         homeCost=cost, revenue=outgoing['value']*rate, price=price,
                         ev=bool(ev or t in active or t in smart)))
    return rows


def replay(rows, opening, closing, plan, name, credit, dynamic=None):
    strategy = plan[name]
    if strategy['status'] != 'modelled':
        raise Pending('plan unavailable')
    prices = plan['agilePrices']
    if name == 'agile' and any(str(r['t']) not in prices for r in rows):
        raise Pending('incomplete frozen Agile prices')
    sales = {s['start']:s['kwh'] for s in strategy['sales']}
    energy = opening
    target = CAPACITY*strategy['targetPct']/100
    cost = income = exported = 0.0
    at19 = None
    for r in rows:
        t, net = r['t'], r['net']
        local = datetime.fromtimestamp(t,UK)
        if (local.hour,local.minute)==(19,0):
            at19 = energy
        hold = t in plan['blocked']
        sale = sales.get(t,0)
        if dynamic is not None and not regular_cheap(t):
            from dynamic_plan import schedule
            data = dynamic.get(t)
            if not data or not 0 < t-data['asOf'] <= 300 or not data['rows'] or data['rows'][0][0]!=t:
                raise Pending('missing pre-slot dynamic input')
            hold = data['rows'][0][2]
            rates = prices if name=='agile' else {str(x[0]):plan['fixedP'] for x in data['rows']}
            sale = schedule(energy,data,rates).get(t,0)
        if regular_cheap(t):
            # Idealised charging spread over remaining cheap half-hours.
            remaining = (plan['household']['trajectory'][0]['start']-t)//1800
            added = max(0,target-energy)/remaining
            net += added/EFFICIENCY
            energy += added
        elif net < 0:
            added = min(-net*EFFICIENCY,CAPACITY-energy)
            net += added/EFFICIENCY
            energy += added
        elif not r['ev'] and not hold:
            floor = RESERVE if local.hour < 19 else MINIMUM
            available = max(0,energy-floor)*EFFICIENCY
            delivered = min(available,net+min(sale,1.75))
            net -= delivered
            energy -= delivered/EFFICIENCY
        if net > 1e-8:
            if r['price'] is None or not math.isfinite(r['price']):
                raise Pending('missing Home rate')
            cost += net*r['price']
        elif net < 0:
            export = min(-net,1.75)
            exported += export
            income += export*(plan['fixedP'] if name=='fixed' else prices[str(t)])/100
    # Revalue any closing energy difference at the assumed overnight refill cost.
    adjustment = (energy-closing)*plan['importP']/100/EFFICIENCY
    recorded = sum(r['revenue']-r['homeCost'] for r in rows)
    return dict(estimatedHomeCost=cost,exportKwh=exported,exportGbp=income,
                closingKwh=energy,at19Kwh=at19,stockAdjustmentGbp=adjustment,
                deltaBeforeCreditsGbp=income-cost-recorded+adjustment,
                deltaAfterPostedPackGbp=income-cost-recorded+adjustment-credit)


def score(db, history, plan, evidence, dynamic=None):
    day = date.fromisoformat(plan['day'])
    times = window(day)
    rows = observations(db,history,times,evidence)
    opening,closing = soc(db,times.start),soc(db,times.stop)
    credit = sum(r['gbp'] for r in history['billCredits']
                 if r['day']==plan['day'] and r['kind']=='charge-pack')
    result = dict(day=plan['day'],openingKwh=opening,recordedClosingKwh=closing,
                  recordedExportGbp=sum(r['revenue'] for r in rows),
                  supplierHomeGbp=sum(r['homeCost'] for r in rows),postedPackGbp=credit)
    for name in ('fixed','agile'):
        try:
            result[name] = replay(rows,opening,closing,plan,name,credit)
        except Pending as exc:
            result[name] = dict(pending=str(exc))
        if dynamic is not None:
            try:
                result['dynamic_'+name] = replay(rows,opening,closing,plan,name,credit,dynamic)
            except Pending as exc:
                result['dynamic_'+name] = dict(pending=str(exc))
    return result


def review(db, store, now):
    if not store.execute("SELECT 1 FROM sqlite_master WHERE name='strategy_history'").fetchone():
        print('VPP comparison awaiting first evening snapshot')
        return
    finals = store.execute("""SELECT day,plan FROM strategy_history WHERE stage='final'
                           ORDER BY day DESC""").fetchall()
    finished = [(d,p) for d,p in finals if window(date.fromisoformat(d)).stop <= now]
    if not finished:
        print('VPP comparison awaiting completed final strategy')
        return
    history = accounting.read(db)
    evidence = observed_charging_slots(db)
    with store:
        store.execute('CREATE TABLE IF NOT EXISTS vpp_scores(day TEXT PRIMARY KEY, detail TEXT)')
        for i,(day,raw) in enumerate(finished[:30]):
            try:
                w = window(date.fromisoformat(day))
                dynamic = {}
                if store.execute("SELECT 1 FROM sqlite_master WHERE name='dynamic_inputs'").fetchone():
                    dynamic = {t:json.loads(detail) for t,detail in store.execute(
                        'SELECT start,detail FROM dynamic_inputs WHERE start>=? AND start<?',(w.start,w.stop))}
                result = score(db,history,json.loads(raw),evidence,dynamic)
            except Pending as exc:
                result = dict(day=day,pending=str(exc))
            store.execute('INSERT OR REPLACE INTO vpp_scores VALUES (?,?)',
                          (day,json.dumps(result,allow_nan=False)))
            if i==0:
                print('Estimated VPP comparison GBP, positive favours simulation',result)


if __name__ == '__main__':
    with sqlite3.connect('file:/data/readings.sqlite3?mode=ro',uri=True) as db, \
            sqlite3.connect('/data/solar_forecasts.sqlite3') as store:
        review(db,store,time.time())
