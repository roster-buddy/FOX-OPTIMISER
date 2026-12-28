"""Read-only incremental overnight storage comparison. Never dispatches power."""
import json
import price_tail
import math
import re
from datetime import date, datetime, timezone
from vpp_comparison import freeze, window
from urllib.parse import urlencode
from urllib.request import urlopen

from overnight_target import CAPACITY, EFFICIENCY, simulate
from solar_report import UK

PRODUCT = 'AGILE-OUTGOING-19-05-13'
EXPORT_KW = 3.5


def stamp(t):
    return datetime.fromtimestamp(t, timezone.utc).isoformat()


def agile_prices(times, region):
    prices = fetch_rates(times, region)
    # One wider request for a small gap, retaining only exact requested slots.
    missing = [t for t in times if t not in prices]
    if prices and 1 <= len(missing) <= 3:
        try:
            retry = fetch_rates(range(missing[0]-1800,missing[-1]+3600,1800),region)
        except (OSError,ValueError,KeyError,TypeError,AttributeError):
            return prices
        if all(prices[t]==retry[t] for t in prices.keys() & retry.keys()):
            prices.update({t:retry[t] for t in missing if t in retry})
    return prices


def fetch_rates(times, region):
    if not re.fullmatch('[A-P]',region):
        raise ValueError('Invalid tariff region')
    query = urlencode(dict(period_from=stamp(times[0]),period_to=stamp(times[-1]+1800),page_size=max(100,len(times))))
    url = (f'https://api.octopus.energy/v1/products/{PRODUCT}/electricity-tariffs/'
           f'E-1R-{PRODUCT}-{region}/standard-unit-rates/?{query}')
    with urlopen(url,timeout=15) as response:
        data = json.load(response)
    prices = {}
    for item in data['results']:
        a,b = [datetime.fromisoformat(item[k].replace('Z','+00:00')) for k in ('valid_from','valid_to')]
        rate = item['value_inc_vat']
        if not (a.tzinfo and b.tzinfo and b.timestamp()-a.timestamp()==1800
                and math.isfinite(rate) and a.timestamp() not in prices):
            raise ValueError('Invalid Agile interval')
        prices[a.timestamp()] = rate
    return {t:prices[t] for t in times if t in prices}


def charge_ranges(schedule):
    for pair in schedule.split(',') if schedule else []:
        bounds = []
        for clock in pair.strip().split('-'):
            dt = datetime.strptime(clock,'%H:%M')
            bounds.append(dt.hour*60+dt.minute)
        a,b = bounds
        yield from ([(a,b)] if a < b else [(a,1440),(0,b)])


def blocked_times(times, schedule, *, now=None):
    blocked = set()
    for lo,hi in charge_ranges(schedule):
        for t in times:
            local = datetime.fromtimestamp(t,UK)
            start = local.hour*60+local.minute
            end = start+30
            if now is not None and t <= now < t+1800:
                start += (now-t)/60
            if start < hi and end > lo:
                blocked.add(t)
    return blocked


def allocate(plan, rows, prices, blocked, import_p, provisional=False):
    """Add stored energy only if it fits above the baseline until sold.
    Preserve each baseline solar charge. Skip slots with excess PV entirely.
    """
    path = plan['trajectory']
    times = [p['start'] for p in path]
    if any(t not in prices for t in times) and not (provisional and price_tail.tail_only(times,prices)):
        return dict(status='pending',priced=sum(t in prices for t in times))
    # Round headroom down to avoid claiming capacity from rounded SOC values.
    room = [max(0,CAPACITY*(100-p['socPct']-.001)/100) for p in path]
    room[0] = CAPACITY*(100-plan['target0530Pct'])/100
    cost_p = import_p/(EFFICIENCY**2)
    sales = []
    for i in sorted((i for i,t in enumerate(times) if t in prices), key=lambda i: (-prices[times[i]],-i)):
        t = times[i]
        if t in blocked or prices[t] <= cost_p or rows[t]['solarKwh'] > rows[t]['loadKwh']:
            continue
        # Additional energy exists from 05:30 until this slot. The household
        # trajectory is untouched after its sale, including the 19:00 floor.
        stored = min(min(room[:i+1]), EXPORT_KW*.5/EFFICIENCY)
        if stored <= 1e-8:
            continue
        for j in range(i+1):
            room[j] -= stored
        sales.append(dict(start=t,kwh=stored*EFFICIENCY,pence=prices[t]))
    energy = sum(x['kwh'] for x in sales)
    purchase = energy/(EFFICIENCY**2)
    revenue = sum(x['kwh']*x['pence'] for x in sales)/100
    cost = purchase*import_p/100
    return dict(status='modelled',targetPct=plan['target0530Pct']+energy*100/(CAPACITY*EFFICIENCY),
                extraImportKwh=purchase,exportKwh=energy,revenueGbp=revenue,
                costGbp=cost,marginGbp=revenue-cost,sales=sorted(sales,key=lambda x:x['start']))


def compare(db, store, demand, buffer_pct=10, import_p=3.3, fixed_p=12, region='E'):
    if demand['status'] != 'complete':
        return
    if not 0 <= buffer_pct <= 100 or not all(map(math.isfinite,(import_p,fixed_p))):
        raise ValueError('Check scenario settings')
    intervals = [dict(r,loadKwh=r['loadKwh']*(1+buffer_pct/100)) for r in demand['intervals']]
    plan = simulate(intervals,1)
    if plan['status'] != 'modelled':
        print('Export demo unavailable',plan['status'])
        return
    times = [p['start'] for p in plan['trajectory']]
    rows = {r['start']:r for r in intervals}
    latest = db.execute('SELECT payload FROM snapshots ORDER BY time DESC LIMIT 1').fetchone()
    snap = json.loads(latest[0]) if latest else {}
    schedule = snap.get('readings',{}).get('ev_charge_slots',{}).get('value') if snap.get('connected') else None
    blocked = blocked_times(times,schedule)
    print('Conditional demo only | EV availability unverified | undated slots excluded',len(blocked))
    print('Assumed p/kWh import / fixed export',import_p,fixed_p,'| Agile region',region)
    print('Expected solar | load buffer %',buffer_pct,'| household target %',plan['target0530Pct'])
    result = dict(day=demand['day'],issued=demand['issued'],household=plan,bufferPct=buffer_pct,
                  importP=import_p,fixedP=fixed_p,region=region,evVerified=False,blocked=sorted(blocked))
    prices = {}
    if datetime.fromisoformat(demand['issued']).astimezone(UK).hour >= 16:
        try:
            prices = agile_prices(window(date.fromisoformat(demand['day'])),region)
        except (OSError,ValueError,KeyError,TypeError,AttributeError) as exc:
            print('Agile request failed',type(exc).__name__)
    else:
        print('Agile checks start at 16:00 London')
    result['agilePrices'] = {str(t):p for t,p in prices.items()}
    prices = {t:prices[t] for t in times if t in prices}
    for name, tariff in [('fixed',{t:fixed_p for t in times}),('agile',prices)]:
        p = allocate(plan,rows,tariff,blocked,import_p)
        result[name] = p
        if p['status'] == 'pending':
            if name=='agile' and price_tail.tail_only(times,tariff):
                result['partialAgile']=allocate(plan,rows,tariff,blocked,import_p,provisional=True)
                result['partialAgile']['status']='provisional'
            print(name,'pending',p['priced'],'of',len(times),'prices')
            continue
        print(name,'05:30 % / extra import kWh / export kWh / gross margin GBP',
              *[round(p[k],3) for k in ('targetPct','extraImportKwh','exportKwh','marginGbp')])
        print(name,'London time, kWh, p/kWh',[(datetime.fromtimestamp(x['start'],UK).strftime('%H:%M'),
              round(x['kwh'],3),x['pence']) for x in p['sales']])
    with store:
        store.execute('CREATE TABLE IF NOT EXISTS export_demo(day TEXT PRIMARY KEY, detail TEXT)')
        store.execute('INSERT OR REPLACE INTO export_demo VALUES (?,?)',
                      (demand['day'],json.dumps(result,allow_nan=False)))
    # Freeze the actual input to the plan, before later weather revisions.
    if demand.get('solarIssued'):
        result['solarIssued']=demand['solarIssued']
        result['solarProfile']={str(r['start']):r['solarKwh'] for r in intervals}
    freeze(store,result,datetime.now(UK))
    try:
        price_tail.refresh_today(store,datetime.now(UK),region,agile_prices)
    except (OSError,ValueError,KeyError,TypeError,AttributeError) as exc:
        print('Today Agile refresh pending',type(exc).__name__)
