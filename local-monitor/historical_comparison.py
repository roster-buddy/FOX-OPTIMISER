"""Read-only, perfect-hindsight tariff sensitivity. Never sends inverter commands."""
from collections import Counter
from datetime import date, datetime, timedelta
from math import isfinite
import sqlite3
import time

import accounting
from battery_audit import LIMIT, nearest
from export_demo import agile_prices
import financial_adapter as finance
from recovery_review import USABLE
from foxcloud_samples import integrate, MAX_GAP
from tariff_policy import observed_charging_slots, regular_cheap
from vpp_comparison import Pending, UK, observations, window

DAY = timedelta(days=1)
# AC energy consumed and delivered per displayed SOC percentage point.
# 5–100% spans the usable range. Do not apply the reserve twice.
MODELS = {
    'Site medians (32 charge, 41 discharge windows)': (.10311, .06835),
    '9.72 usable kWh, assumed 95% each way': (USABLE/95/.95, USABLE/95*.95),
}
CAP = LIMIT/2
POWER = 5/2  # 5 kW AC output; same assumed input ceiling
EPS = 1e-9


def cost(net, buy, sell):
    return net*(buy if net >= 0 else sell)


def constrain(rows, solar, maximum):
    for r in rows:
        t = r['t']
        r['ev'] = r['ev'] or t in maximum
        m = solar.get(t)
        if not m or m[1] != 1800 or not isfinite(m[0]):
            raise Pending('incomplete Meter 2')
        # Noise or time offsets cannot create more surplus than Meter 2 generation.
        r['correction'] = max(0,min(0,m[0])-r['net'])
        r['net'] += r['correction']


def prepare(rows, agile):
    for r in rows:
        t = r['t']
        if t not in agile or not isfinite(agile[t]):
            raise Pending('missing Agile E prices')
        if r['price'] is None or not isfinite(r['price']) or r['price'] < 0:
            raise Pending('missing or invalid Home rate')
        local = datetime.fromtimestamp(t, UK)
        r.update(cheap=regular_cheap(t), clock=local.strftime('%H:%M'),
                 fixed=.12, agile=agile[t]/100)


def optimise(rows, opening, closing, rates, tariff):
    """Shortest path over feasible SOC states. Keep exact boundary states."""
    if not (5 <= opening <= 100 and 5 <= closing <= 100):
        raise Pending('SOC outside model range')
    states = sorted({opening, closing, *range(5,101)})
    charge, discharge = rates
    paths = {opening:0.}
    steps = []
    for r in rows:
        net, buy, sell = r['net'], r['price'], r[tariff]
        # Hold during known EV slots and overnight. Solar surplus may charge
        # outside the cheap window. Curtail excess solar at the connection cap.
        lower = 0 if r['ev'] or r['cheap'] else -min(POWER,max(0,net+CAP))
        upper = POWER if r['cheap'] else min(POWER,max(0,-net))
        paths_next, previous = {}, {}
        for before, total in paths.items():
            if r['clock']=='19:00' and before < 20:
                continue
            for after in states:
                delta = after-before
                flow = delta*(charge if delta>0 else discharge)
                if flow < lower-EPS:
                    continue
                if flow > upper+EPS:
                    break
                grid = max(-CAP,net+flow)
                candidate = total+cost(grid,buy,sell)
                if after not in paths_next or candidate < paths_next[after]-EPS:
                    paths_next[after] = candidate
                    previous[after] = (before,grid,flow)
        steps.append(previous)
        paths = paths_next
    if closing not in paths:
        raise Pending('cannot match closing SOC and reserve')
    trace = []
    state = closing
    for r, prev in zip(reversed(rows),reversed(steps)):
        before,grid,flow = prev[state]
        trace.append((r['clock'],before,state,grid,flow))
        state = before
    return paths[closing], trace[::-1]


def replay(rows, opening, closing, pack, rates):
    baseline = sum(cost(max(-CAP,r['net']),r['price'],.12) for r in rows)
    recorded = sum(r['homeCost']-r['revenue'] for r in rows)-pack
    fixed,_ = optimise(rows,opening,closing,rates,'fixed')
    agile,trace = optimise(rows,opening,closing,rates,'agile')
    return (baseline,recorded,fixed,agile),trace


def show(label, values):
    base,actual,fixed,agile = values
    print(label,'net GBP | solar / VPP / fixed / Agile',*[round(x,4) for x in values])
    print('Savings vs solar GBP | VPP / fixed / Agile',*[round(base-x,4) for x in values[1:]])
    print('Agile advantage vs VPP GBP',round(actual-agile,4))


def collect(db,now):
    h = accounting.read(db)
    evidence = observed_charging_slots(db)
    soc = db.execute("SELECT time,value FROM foxcloud_samples WHERE metric='soc' ORDER BY time").fetchall()
    last = finance.london_date(now)
    if finance.boundary(last)>now:
        last -= DAY
    skipped, ready = Counter(), []
    day = finance.INSTALLATION
    while day <= last:
        times = window(day)
        try:
            opening,closing = (nearest(soc,t) for t in (times.start,times.stop))
            if opening is None or closing is None:
                raise Pending('missing SOC boundary')
            rows = observations(db,h,times,evidence)
            pts = db.execute("SELECT time,value FROM foxcloud_samples WHERE metric='meter2' AND time BETWEEN ? AND ? ORDER BY time",
                             (times.start-MAX_GAP,times.stop+MAX_GAP)).fetchall()
            constrain(rows,integrate(pts,times.start,times.stop,slots=True)[2],evidence[2])
            pack = sum(x['gbp'] for x in h['billCredits']
                       if x['day']==str(day) and x['kind']=='charge-pack')
            ready.append((day,rows,opening,closing,pack))
        except Pending as exc:
            skipped[str(exc)] += 1
            if day==date(2026,12,22):
                print(day,'skipped',exc)
        day += DAY
    db.rollback()
    return ready,skipped


def historical_prices(ready):
    prices = {}
    if ready:
        first = window(ready[0][0]).start
        for end in range(window(ready[-1][0]).stop,first,-672*1800):
            try:
                prices.update(agile_prices(range(max(first,end-672*1800),end,1800),'E'))
            except (OSError,ValueError,KeyError,TypeError):
                print('Price batch unavailable ending',finance.london_date(end))
    return prices


def run(db,now):
    ready,skipped = collect(db,now)
    print('Hindsight only | region E | 12p fixed | no Pack on either alternative')
    print('Home net demand inferred from Octopus and Fox flows. EV bills and standing charges excluded.')
    print('3.5 kW average export cap on simulations only. No wear cost or instantaneous guarantee.')
    print('VPP uses posted credit dates and supplier Home estimates. Unobserved slots use dated band rates if available.')
    print('SOC step 1%, observed endpoints, 5% minimum, 20% at 19:00. EV holds discharge. Overnight grid charging only.')
    print('Eligible before prices and feasibility',len(ready))
    prices = historical_prices(ready)
    totals = {label:[] for label in MODELS}
    included = []
    for index,(day,rows,opening,closing,pack) in enumerate(ready,1):
        if index%10==0:
            print('Processed',index,'of',len(ready))
        try:
            prepare(rows,prices)
            results = {label:replay(rows,opening,closing,pack,rates) for label,rates in MODELS.items()}
        except Pending as exc:
            skipped[str(exc)] += 1
            if day==date(2026,12,22):
                print(day,'skipped',exc)
            continue
        included.append(day)
        for label,(values,trace) in results.items():
            totals[label].append(values)
            if day==date(2026,12,22):
                show(str(day)+' '+label,values)
                print('Agile SOC %',[(clock,before) for clock,before,_,_,_ in trace
                                     if clock in ('05:30','19:00')], 'close',closing)
                print('Agile grid kWh | home+battery imports / exports',
                      round(sum(max(0,x[3]) for x in trace),3), round(sum(max(0,-x[3]) for x in trace),3))
                print('Agile exports (start, kWh)',[(clock,round(-grid,3))
                      for clock,_,_,grid,_ in trace if grid < -EPS])
    print('Matched days',len(included),'| excluded',dict(skipped))
    print('Excess inferred surplus removed kWh', round(sum(r['correction'] for d,rs,_,_,_ in ready if d in included for r in rs),3))
    print('Pack posted on matched days GBP',round(sum(p for d,_,_,_,p in ready if d in included),2))
    if included:
        for label,values in totals.items():
            show(label,tuple(map(sum,zip(*values))))
    print('No forecast score or payback update. SOC calibration and inferred site demand remain provisional.')


if __name__=='__main__':
    with sqlite3.connect('file:/data/readings.sqlite3?mode=ro',uri=True) as db:
        db.execute('BEGIN')
        run(db,time.time())
