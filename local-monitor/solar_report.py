"""On-demand, read-only solar diagnostic. Weather data by Open-Meteo."""
import argparse
import json
import math
import sqlite3
from datetime import datetime, timedelta
from statistics import median, mean
from urllib.parse import urlencode
from urllib.request import urlopen
from zoneinfo import ZoneInfo

from financial_adapter import civil_start
from foxcloud_samples import integrate, MAX_GAP
from household_learning import zero_flow_slots

UK = ZoneInfo('Europe/London')
DAY = timedelta(days=1)
GTI = 'global_tilted_irradiance'


def weather(lat, lon, first, last, archive):
    host = 'previous-runs-api' if archive else 'api'
    field = GTI + ('_previous_day1' if archive else '')
    query = urlencode(dict(latitude=lat, longitude=lon, tilt=35, azimuth=-70,
                           start_date=first, end_date=last, hourly=field,
                           timezone='GMT', timeformat='unixtime'))
    with urlopen(f'https://{host}.open-meteo.com/v1/forecast?{query}', timeout=30) as response:
        hourly = json.load(response)['hourly']
    # GTI is a preceding-hour average. Split equally, conserving hourly energy.
    result = {}
    for end, watts in zip(hourly["time"], hourly[field]):
        if watts is not None and math.isfinite(watts) and watts >= 0:
            for t in (end-3600, end-1800):
                result[t] = watts / 2000
    return result


def readings(db, start, end):
    def points(metric):
        return db.execute('SELECT time,value FROM foxcloud_samples WHERE metric=? '
                          'AND time BETWEEN ? AND ? ORDER BY time',
                          (metric, start-MAX_GAP, end+MAX_GAP)).fetchall()
    quiet = set.intersection(*(zero_flow_slots(points(m), start, end)
                               for m in ('load', 'charge', 'discharge')))
    # The external meter reports generation as negative power.
    power = [(t, max(0, -v)) for t, v in points('meter2') if math.isfinite(v)]
    slots = integrate(power, start, end, slots=True)[2]
    return {t: kwh for t, (kwh, seconds) in slots.items()
            if seconds >= 1710 and t not in quiet}


def slots(day):
    return range(civil_start(day), civil_start(day+DAY), 1800)


def periods(times):
    """Split the scoring window at London noon, including summer time."""
    morning, afternoon = [], []
    for t in times:
        (morning if datetime.fromtimestamp(t, UK).hour < 12 else afternoon).append(t)
    return morning, afternoon


def calibrate(today, past, actual):
    training, test = [], []
    for age in range(60, 0, -1):
        day = today - age*DAY
        # Require full coverage across possible UK daylight, including cloudy hours.
        times = [t for t in slots(day) if 3 <= (t // 3600) % 24 < 22]
        if not all(t in past and t in actual for t in times):
            continue
        sun = sum(past[t] for t in times)
        output = sum(actual[t] for t in times)
        if age <= 7:
            test.append((day, sun, output))
        elif sun >= .1:
            training.append(output/sun)
    if len(training) < 7 or median(training) <= 0:
        raise ValueError(f'Insufficient usable solar history ({len(training)} training days)')
    scale = median(training)
    return scale, len(training), [(d, s*scale, y) for d, s, y in test]


def report(db, lat, lon, today):
    first = today - 60*DAY
    actual = readings(db, civil_start(first), civil_start(today))
    past = weather(lat, lon, first-DAY, today, True)
    scale, count, test = calibrate(today, past, actual)
    print('Open-Meteo | 24-hour lead | training days', count, '| test days', len(test))
    for day, prediction, measured in test:
        print(day, 'forecast / Meter 2 kWh', round(prediction, 2), round(measured, 2))
    if test:
        print('Mean absolute error kWh/day', round(mean(abs(p-y) for _, p, y in test), 2))
        for i, label in enumerate(('Before noon', 'From noon')):
            errors=[]
            for day, _, _ in test:
                times=periods(t for t in slots(day) if 3 <= t//3600 % 24 < 22)[i]
                errors.append(sum(past[t]*scale-actual[t] for t in times))
            print(label, 'London | MAE / bias kWh',round(mean(map(abs,errors)),3),round(mean(errors),3))
    for day in (today-age*DAY for age in range(7,0,-1)):
        times=[t for t in slots(day) if 3 <= t//3600 % 24 < 22]
        gaps=[sum(t not in source for t in times) for source in (past,actual)]
        if any(gaps):
            print(day,'excluded | missing half-hours weather / usable Meter 2',*gaps)
    future = weather(lat, lon, today, today+2*DAY, False)
    tomorrow = today + DAY
    if not all(t in future for t in slots(tomorrow)):
        raise ValueError('Incomplete weather forecast for tomorrow')
    forecast = {t: future[t]*scale for t in slots(tomorrow)}
    print(tomorrow, 'forecast kWh', round(sum(forecast.values()), 2))
    print('London time | kWh per half-hour (hourly radiation split equally)')
    for t, kwh in forecast.items():
        if kwh >= .0005:
            print(datetime.fromtimestamp(t, UK).strftime('%H:%M %Z'), round(kwh, 3))


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('latitude', type=float)
    parser.add_argument('longitude', type=float)
    args = parser.parse_args()
    try:
        with sqlite3.connect('file:/data/readings.sqlite3?mode=ro', uri=True) as db:
            report(db, args.latitude, args.longitude, datetime.now(UK).date())
    except (OSError, ValueError, KeyError, sqlite3.Error) as exc:
        raise SystemExit(f'Solar report unavailable: {exc}')
