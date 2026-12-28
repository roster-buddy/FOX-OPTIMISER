"""Refresh Open-Meteo hourly and archive the evening prediction separately from read-only telemetry."""
import argparse
from datetime import date, datetime
import json
import os
import sqlite3
from statistics import mean, median, quantiles

from solar_report import DAY, UK, civil_start, readings, slots, weather, calibrate


def profile(day, radiation, scale):
    # Interpolate within each hour, limiting the gradient to keep both halves
    # non-negative and exactly conserve the provider's hourly energy.
    if any(t not in radiation for t in slots(day)):
        raise ValueError('Incomplete forecast, no prediction saved')
    result = {}
    for t in list(slots(day))[::2]:
        half = radiation[t]
        slope = (radiation.get(t+3600, half) - radiation.get(t-3600, half))/8
        delta = min(half, max(-half, slope))
        result[t] = (half-delta)*scale
        result[t+1800] = (half+delta)*scale
    return result


def scores(store, actual, today):
    pairs = []
    for key, predicted in store.execute(
            'SELECT day, expected FROM forecasts WHERE day>=? AND day<? ORDER BY day',
            (str(today-90*DAY), str(today))):
        day = date.fromisoformat(key)
        times = [t for t in slots(day) if 3 <= t//3600 % 24 < 22]
        if all(t in actual for t in times):
            pairs.append((day, predicted, sum(actual[t] for t in times)))
    return pairs


def run(db, store, lat, lon, now, clock):
    today = now.astimezone(UK).date()
    target = today+DAY
    store.execute("""CREATE TABLE IF NOT EXISTS forecasts(
        day TEXT PRIMARY KEY, issued TEXT, expected REAL, detail TEXT)""")
    store.execute("CREATE TABLE IF NOT EXISTS latest(day TEXT PRIMARY KEY, detail TEXT)")
    store.execute("CREATE TABLE IF NOT EXISTS calibration(day TEXT PRIMARY KEY, scale REAL, n INTEGER, low REAL, high REAL)")
    actual = readings(db, civil_start(today-90*DAY), civil_start(today))
    try:
        from solar_accuracy import save
        save(store,actual,today)
    except (sqlite3.Error, ValueError, TypeError, KeyError, ImportError) as error:
        print('Solar validation unavailable',type(error).__name__)
    pairs = scores(store, actual, today)
    for days in (7,30,90):
        errors = [pred-real for d,pred,real in pairs if d >= today-days*DAY]
        print(days, 'days | scored', len(errors), ' | MAE / bias kWh',
              (round(mean(map(abs, errors)),3), round(mean(errors),3)) if errors else 'pending')
    if pairs:
        d,p,y = pairs[-1]
        print('Latest comparison', d, 'forecast / Meter 2 kWh', round(p,3), round(y,3))
    cached = store.execute('SELECT scale,n,low,high FROM calibration WHERE day=?',
                           (str(today),)).fetchone()
    # Refit after the scheduled meter updates. Other runs use the local cache.
    if not cached or now.astimezone(UK).hour in (11,19):
        try:
            past = weather(lat,lon,today-61*DAY,today,True)
            scale, count, _ = calibrate(today,past,actual)
            yields = []
            for age in range(1,61):
                times = [t for t in slots(today-age*DAY) if 3 <= t//3600 % 24 < 22]
                if all(t in past and t in actual for t in times):
                    sun = sum(past[t] for t in times)
                    if sun >= .1:
                        yields.append(sum(actual[t] for t in times)/sun)
            low, _, high = quantiles(yields,n=4,method='inclusive')
            with store:
                store.execute('INSERT OR REPLACE INTO calibration VALUES (?,?,?,?,?)',
                              (str(today),scale,count,low,high))
        except (OSError, ValueError, KeyError):
            if not cached:
                raise
            print('Historical refresh unavailable, using cached calibration')
            scale,count,low,high = cached
    else:
        scale,count,low,high = cached
    future = weather(lat,lon,today-DAY,today+2*DAY,False)
    # Adapt the archived-weather calibration to saved evening forecasts.
    ratios = [y/p for _,p,y in pairs[-30:] if p >= .1]
    adjustment = min(1.25,max(.75,median(ratios))) if len(ratios)>=7 else 1
    profiles = {day:profile(day,future,scale*adjustment) for day in (today,target)}
    issued = clock().astimezone(UK)
    if issued.date() != today:
        raise ValueError('Date changed during weather download, no forecast saved')
    with store:
        for day, values in profiles.items():
            expected = sum(values.values())
            result = dict(day=str(day),issued=issued.isoformat(),trainingDays=count,
                          low=min(expected,expected*low/scale),expected=expected,
                          high=max(expected,expected*high/scale),adjustment=adjustment,
                          halfHours={str(t):v for t,v in values.items()})
            payload = json.dumps(result,allow_nan=False)
            store.execute('INSERT OR REPLACE INTO latest VALUES (?,?)',(str(day),payload))
            if day == target and issued.hour >= 19:
                store.execute('INSERT OR IGNORE INTO forecasts VALUES (?,?,?,?)',
                              (str(day),result['issued'],expected,payload))
        store.execute('DELETE FROM latest WHERE day<?',(str(today),))
    remaining = sum(v for t,v in profiles[today].items() if t >= issued.timestamp())
    print('Today remaining full half-hours kWh',round(remaining,3))
    baseline = store.execute('SELECT issued,expected FROM forecasts WHERE day=?',(str(target),)).fetchone()
    print('Benchmark for tomorrow (issued, kWh)',baseline or 'pending 19:00 London')
    return result


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('latitude',type=float)
    parser.add_argument('longitude',type=float)
    args = parser.parse_args()
    os.umask(0o077)
    def clock():
        return datetime.now(UK)
    with sqlite3.connect('file:/data/readings.sqlite3?mode=ro',uri=True) as db, \
            sqlite3.connect('/data/solar_forecasts.sqlite3') as store:
        result = run(db,store,args.latitude,args.longitude,clock(),clock)
    print('Open-Meteo |',result['day'],'saved at',result['issued'])
    print('Low / expected / high kWh',*[round(result[k],3) for k in ('low','expected','high')])
    print('Calibration days',result['trainingDays'],'adjustment',round(result['adjustment'],3))
    # Keep successful weather updates available even if local demand data is missing.
    try:
        from demand_daily import save
        demand = save(db, store, result, clock())
        from export_demo import compare
        compare(db, store, demand, buffer_pct=float(os.getenv("FOX_DEMO_BUFFER_PCT", "10")))
    except (OSError, sqlite3.Error, ValueError, KeyError, TypeError) as exc:
        print('Demand or export demo unavailable:', type(exc).__name__)
    if clock().hour in (11, 19):
        from vpp_comparison import review
        review(db, store, clock().timestamp())
