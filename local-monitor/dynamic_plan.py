"""Advisory intraday plans. No service calls, dispatch or financial writes."""
from datetime import datetime
import json
import price_tail
import math
import sqlite3
import time

from overnight_target import CAPACITY, EFFICIENCY, MINIMUM, RESERVE
from solar_report import UK, slots
from smart_window import classify, timestamp


def minute(t):
    d = datetime.fromtimestamp(t, UK)
    return d.hour*60+d.minute


def schedule(energy, inputs, rates):
    """Allocate remaining energy above the buffered demand and reserve trajectory."""
    rows = inputs['rows']
    threshold = inputs.get('importP',3.3)/EFFICIENCY**2
    slack, candidates = [], []
    for i,(t,net,hold,fraction) in enumerate(rows):
        if net < 0:
            energy = min(CAPACITY,energy-net*EFFICIENCY)
        elif not hold:
            energy -= net/EFFICIENCY
        floor = RESERVE if minute(t)<1140 else MINIMUM
        slack.append(energy-floor)
        if not hold and net >= 0 and rates.get(str(t),0)>threshold+1e-10:
            candidates.append(i)
    sales = {}
    for i in sorted(candidates,key=lambda j:(rates[str(rows[j][0])],j),reverse=True):
        t,net,_,fraction = rows[i]
        kwh = min(1.75*fraction,2.5*fraction-net,max(0,min(slack[i:]))*EFFICIENCY)
        if kwh > 1e-7:
            sales[t] = kwh
            for j in range(i,len(rows)):
                slack[j] -= kwh/EFFICIENCY
    return sales


def fresh(reading, now):
    ts = timestamp(reading)
    return ts is not None and -1 <= now-ts <= 1200


def number(readings, key, now):
    r = readings.get(key,{})
    x = r.get('value')
    if type(x) in (int,float) and math.isfinite(x) and fresh(r,now):
        return x


def power(readings,key,now):
    value = number(readings,key,now)
    unit = str(readings.get(key,{}).get('unit','')).lower()
    if value is None or value < 0 or unit not in ('w','kw'):
        return None
    return value/1000 if unit=='w' else value


def last_unplugged(payload, now):
    """Age of the last consistent disconnected pair, never proof of liveness."""
    if not payload.get('connected'):
        return None
    readings = payload['readings']
    status, watts = (readings.get(k, {}) for k in ('ev_status', 'ev_power'))
    if (status.get('value') != 'unplugged' or type(watts.get('value')) not in (int,float) or watts.get('value') != 0
            or str(watts.get('unit')).lower() not in ('kw', 'w')):
        return None
    stamps = [timestamp(r) for r in (status, watts) if r.get('status') == 'available']
    if len(stamps) != 2 or any(t is None or t > now+1 for t in stamps):
        return None
    return round(now-min(stamps))


def inputs(payload, now, demand, solar, start, blocked, buffer, import_p, *, assume_idle=False):
    readings = payload['readings']
    state,_ = classify(payload,now)
    ev = state != 'idle' and not assume_idle
    sessions = payload.get('octopusSessions',{})
    free = [e for e in sessions.get('events',[]) if e.get('status')=='joined'
            and e.get('kind') in ('happyHour','powerUp','powerUpOrHappyHour')
            and not sessions.get('multipleAccounts')]
    rate = number(readings,'import_rate',now)
    unit = str(readings.get('import_rate',{}).get('unit','')).lower()
    if rate is not None:
        if unit in ('gbp/kwh','£/kwh'):
            rate *= 100
        elif unit != 'p/kwh':
            rate = None
    cheap = rate is not None and rate <= import_p+.01 and minute(now)>=330
    load,charge,discharge,grid,export = [power(readings,k,now) for k in
                                         ('load','charge','discharge','import','export')]
    # Proxy for residual AC solar, never an export settlement or generation reading.
    proxy = None
    # A positive, recent discharge supports zero simultaneous battery charge.
    # Never carry forward stale positive power or infer missing grid readings.
    zero_inferred = False
    c = readings.get('charge', {})
    ts = timestamp(c)
    if (charge is None and discharge and c.get('status') == 'available'
            and c.get('value') == 0 and str(c.get('unit')).lower() in ('w','kw')
            and ts is not None and ts < now-1200):
        charge = 0
        zero_inferred = True
    if load and None not in (charge,discharge,grid,export):
        proxy = max(0,load+charge+export-grid-discharge)
    current = int(now//1800)*1800
    baseline = {r['start']:r['loadKwh'] for r in demand['intervals']}
    # Bound the impact of a transient appliance. Actual SOC captures past errors.
    change = 0
    if not ev and current not in blocked and load is not None and load>0 and current in baseline:
        change = max(-.1,min(.5,load/2-baseline[current]))
    rows = []
    home = sun = 0.0
    for t in sorted(baseline):
        if t+1800<=start or not 330<=minute(t)<1410:
            continue
        fraction = min(1,(t+1800-start)/1800)
        expected = max(0,baseline[t]+change*max(0,1-(t-current)/3600))
        pv = solar['halfHours'][str(t)]
        if proxy is not None and current in baseline:
            correction = proxy/2 - solar['halfHours'][str(current)]
            pv = max(0,pv+max(-.25,min(.25,correction))*max(0,1-(t-current)/3600))
        hold = (t in blocked or (ev and t <= current+1800) or (cheap and t==current)
                or any(e['start']<(t+1800)*1000 and e['end']>t*1000 for e in free))
        home += expected*fraction
        sun += pv*fraction
        rows.append([t,(expected*(1+buffer/100)-pv)*fraction,hold,fraction])
    joined = any(e['start']<=now*1000<e['end'] for e in free)
    return dict(rows=rows,homeKwh=home,solarKwh=sun,importP=import_p,ev=state,cheap=cheap,joined=joined,chargeZeroInferred=zero_inferred,solarProxyKw=proxy,solarIssued=solar['issued'],asOf=now)


def closing(soc, rows, sales):
    energy = soc*CAPACITY/100
    for t,net,hold,fraction in rows:
        if net < 0:
            energy = min(CAPACITY,energy-net*EFFICIENCY)
        elif not hold:
            floor = RESERVE if minute(t)<1140 else MINIMUM
            available = max(0,energy-floor)*EFFICIENCY
            energy -= min(available,2.5*fraction,net+sales.get(t,0))/EFFICIENCY
    return 100*energy/CAPACITY


def refresh(store, payload, now):
    from export_demo import blocked_times, charge_ranges
    local = datetime.fromtimestamp(now,UK)
    day = str(local.date())
    if not 320 <= minute(now) < 1410:
        return dict(status='outside planning window')
    def get(table):
        row = store.execute('SELECT detail FROM '+table+' WHERE day=?',(day,)).fetchone()
        return json.loads(row[0]) if row else None
    solar,demand = get('latest'),get('demand_latest')
    if not solar or not demand or demand['status']!='complete':
        return dict(status='awaiting complete forecast')
    if not 0 <= now-datetime.fromisoformat(solar['issued']).timestamp() <= 7200:
        return dict(status='stale solar forecast')
    row = None
    if store.execute("SELECT 1 FROM sqlite_master WHERE name='strategy_history'").fetchone():
        row = store.execute("SELECT plan FROM strategy_history WHERE day=? AND stage='final'",(day,)).fetchone()
    plan = json.loads(row[0]) if row else {}
    readings = payload['readings']
    clocks = readings.get('ev_charge_slots',{}).get('value')
    blocked = blocked_times(slots(local.date()),clocks,now=now)
    def build(start):
        return inputs(payload,now,demand,solar,start,blocked,plan.get('bufferPct',10),plan.get('importP',3.3))
    live = build(now)
    soc = number(readings,'soc',now)
    summary = dict(status='preview',day=day,asOf=now,socPct=soc,ev=live['ev'],
                   frozenPlan=bool(plan),solarIssued=solar['issued'],cheap=live['cheap'])
    # A recently read HA state with an older percentage can support a labelled
    # preview when separate inverter telemetry is recent. Never redate the SOC.
    if soc is None and payload.get('connected') is True:
        raw = readings.get('soc',{})
        power_state = readings.get('inverter_bat_power',{})
        fetched = payload.get('fetched_at')
        stamp, power_stamp = timestamp(raw), timestamp(power_state)
        value, watts = raw.get('value'), power_state.get('value')
        if (type(fetched) in (int,float) and 0 <= now-fetched <= 120
                and raw.get('status')=='available' and raw.get('unit')=='%'
                and type(value) in (int,float) and 0 <= value <= 100
                and stamp is not None and 1200 < now-stamp <= 3600
                and power_state.get('status')=='available'
                and str(power_state.get('unit')).lower() in ('w','kw')
                and type(watts) in (int,float) and math.isfinite(watts)
                and power_stamp is not None and 0 <= now-power_stamp <= 420):
            soc = value
            summary.update(socPct=value, assumedSoc=True)
    age = last_unplugged(payload,now)
    summary['evLastUnpluggedAgeSeconds'] = age
    stale_pair = age is not None and live['ev']=='unknown'
    if stale_pair:
        summary['ev']='unplugged_last_reported_unverified'
    # Only the live simulation can assume an unchanged unplugged pair.
    # A recent HA fetch does not prove the charger is online. Replay stays conservative.
    fetched = payload.get('fetched_at')
    assumed = (stale_pair and age <= 86400 and type(fetched) in (int,float)
               and 0 <= now-fetched <= 120 and payload.get('connected') is True)
    if assumed:
        live = inputs(payload,now,demand,solar,now,blocked,plan.get('bufferPct',10),
                      plan.get('importP',3.3),assume_idle=True)
        summary['ev']='assumed_unplugged'
        summary['evAssumedUnplugged']=True
    summary['previewVersion']=2
    if soc is None or not 0<=soc<=100:
        summary['status']='SOC unavailable'
    elif minute(now)<330:
        summary['status']='awaiting 05:30'
    else:
        current = live['rows'][0][0]
        summary['ohmeSlotNow'] = any(lo <= minute(now) < hi for lo,hi in charge_ranges(clocks))
        summary['ohmeSlotUpcoming'] = current in blocked and not summary['ohmeSlotNow']
        summary['sessionSlotNow'] = any(
            e.get('status') == 'joined' and e.get('kind') in ('happyHour','powerUp','powerUpOrHappyHour')
            and e['start'] < (current+1800)*1000 and e['end'] > current*1000
            for e in payload.get('octopusSessions',{}).get('events',[])
            if not payload.get('octopusSessions',{}).get('multipleAccounts'))
        summary['holdNow']=live['rows'][0][2]
        summary['exportBreakEvenP']=round(live['importP']/EFFICIENCY**2,4)
        summary['target2330Pct']=5
        summary.update(homeKwh=live['homeKwh'],solarKwh=live['solarKwh'],
                       capacityKwh=CAPACITY,chargeEfficiency=EFFICIENCY)
        summary['solarProxyKw']=live['solarProxyKw']
        summary['chargeZeroInferred']=live['chargeZeroInferred']
        summary['evPrecaution']=live['ev']=='unknown' and not assumed
        summary['joinedSessionNow']=live['joined']
        summary['reviewCharging']=live['cheap'] or live['joined']
        rates = {str(t):plan.get('fixedP',12) for t,_,_,_ in live['rows']}
        if stale_pair and not assumed:
            # Display only. Never persist this assumption in pre-slot replay inputs.
            idle = inputs(payload,now,demand,solar,now,blocked,plan.get('bufferPct',10),
                          plan.get('importP',3.3),assume_idle=True)
            summary['ifStillUnpluggedHoldNow']=idle['rows'][0][2]
            sales = schedule(soc*CAPACITY/100,idle,rates)
            summary['ifStillUnpluggedFixedExportKwh']=round(sum(sales.values()),3)
        for name,prices in [('fixed',rates),('agile',price_tail.current(store,local.date(),plan))]:
            missing=[int(t) for t in rates if t not in prices]
            partial=name=='agile' and len(missing)==1 and minute(missing[0])==1380 and len(rates)>1
            if partial:
                summary['agileProvisional']=True
            if not missing or partial:
                sales = schedule(soc*CAPACITY/100,live,prices)
                summary[name+'RemainingExportKwh'] = round(sum(sales.values()),3)
                summary[name+'Sales'] = sales
                summary[name+'ClosingPct']=closing(soc,live['rows'],sales)
                summary[name+'IncomeGbp']=sum(v*prices[str(t)] for t,v in sales.items())/100
    with store:
        store.execute('CREATE TABLE IF NOT EXISTS dynamic_inputs(start INTEGER PRIMARY KEY, detail TEXT)')
        store.execute('CREATE TABLE IF NOT EXISTS dynamic_latest(id INTEGER PRIMARY KEY, detail TEXT)')
        store.execute('INSERT OR REPLACE INTO dynamic_latest VALUES (1,?)',(json.dumps(summary),))
        # Only information observed BEFORE the boundary can enter the later replay.
        nxt = (int(now)//1800+1)*1800
        if plan and nxt-now<=300 and 330<=minute(nxt)<1410:
            store.execute('INSERT OR REPLACE INTO dynamic_inputs VALUES (?,?)',
                          (nxt,json.dumps(build(nxt),allow_nan=False)))
    return summary


def update(directory, payload, now):
    path = directory / 'solar_forecasts.sqlite3'
    if not path.exists():
        return dict(status='awaiting solar store')
    with sqlite3.connect(path,timeout=.25) as store:
        return refresh(store,payload,now)


if __name__ == '__main__':
    with sqlite3.connect('file:/data/solar_forecasts.sqlite3?mode=ro',uri=True) as store:
        if not 320 <= minute(time.time()) < 1410:
            raise SystemExit('Next daytime planning window starts at 05:20 London')
        for _ in range(40):
            if store.execute("SELECT 1 FROM sqlite_master WHERE name='dynamic_latest'").fetchone():
                row = store.execute('SELECT detail FROM dynamic_latest WHERE id=1').fetchone()
                if row and json.loads(row[0]).get('previewVersion')==2 and time.time()-json.loads(row[0])['asOf']<100:
                    report = json.loads(row[0])
                    for key,value in report.items():
                        if key.endswith('Sales'):
                            value = [(datetime.fromtimestamp(int(t),UK).strftime('%H:%M'),round(kwh,3))
                                     for t,kwh in sorted(value.items())]
                        print(key,value)
                    break
            time.sleep(2)
        else:
            print('Awaiting fresh preview. Check demand coverage and monitor logs.')
