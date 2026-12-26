"""Read-only export screening and empirical energy calibration. No dispatch."""
import argparse
import json
import time
from bisect import bisect_left
from datetime import date, datetime, timedelta, timezone
import sqlite3
from statistics import median

import accounting
import financial_adapter as finance
from foxcloud_samples import integrate, MAX_GAP

LIMIT = 3.5
DAY = timedelta(days=1)


def meter(rows):
    return {r['start']//1000: r['value'] for r in rows
            if r['start'] % 1800000 == 0 and r['end'] == r['start'] + 1800000
            and accounting.number(r.get('value')) and r['value'] >= 0}


def screen(label, samples, factor, start, stop):
    values = [(v*factor, t) for t, v in samples if start <= t < stop]
    high = sorted((x for x in values if x[0] > LIMIT), reverse=True)
    print(label, len(values), 'observations | above 3.5 kW', len(high))
    for kw, t in high[:8] or sorted(values, reverse=True)[:1]:
        print(' ', datetime.fromtimestamp(t, timezone.utc).isoformat(), round(kw, 4), 'kW')
    return high


def nearest(points, t):
    i = bisect_left(points, (t,))
    pick = min(points[max(i-1, 0):i+1], key=lambda p: abs(p[0]-t), default=None)
    if pick and abs(pick[0]-t) <= 180 and 0 <= pick[1] <= 100:
        return pick[1]


def block(series, imp, exp, start, end):
    times = range(start, end, 1800)
    if any(t not in imp or t not in exp for t in times):
        return
    a, b = (nearest(series['soc'], t) for t in (start, end))
    if a is None or b is None:
        return
    totals = {}
    for key, points in series.items():
        if key == 'soc':
            continue
        lo = bisect_left(points, (start-MAX_GAP,))
        hi = bisect_left(points, (end+MAX_GAP+1,))
        energy, seconds, slots = integrate(points[lo:hi], start, end, slots=True)
        if seconds != end-start:
            return
        totals[key] = energy
        if key == 'load' and any(x[0] <= 0 for x in slots.values()):
            return
    incoming, outgoing = (sum(m[t] for t in times) for m in (imp, exp))
    # Positive = net battery delivery inferred at the AC site boundary.
    net = totals['load'] + totals['meter2'] + outgoing - incoming
    fox = totals['discharge'] - totals['charge']
    return dict(startPct=a, endPct=b, load=totals['load'], solar=-totals['meter2'],
                octImport=incoming, octExport=outgoing, foxExport=totals['export'],
                foxImport=totals['import'], batteryNet=fox, siteNet=net,
                difference=fox-net, charge=totals['charge'], discharge=totals['discharge'])


def calibrate(rows, direction):
    # Broad single-direction swings reduce SOC rounding and cycling error.
    ratios = []
    for r in rows:
        swing = direction*(r['startPct']-r['endPct'])
        reverse = r['charge' if direction == 1 else 'discharge']
        if swing >= 30 and reverse <= .1 and direction*r['siteNet'] > 0:
            ratios.append(direction*r['siteNet']/swing)
    return len(ratios), median(ratios) if len(ratios) >= 5 else None


def snapshot_exports(db, start, stop):
    # A minute poll may copy the same older sensor report many times.
    seen = {}
    for t, payload in db.execute('SELECT time,payload FROM snapshots WHERE time>=? AND time<?', (start,stop)):
        try:
            r = json.loads(payload)['readings']['export']
            stamp = datetime.fromisoformat((r.get('last_reported') or r['last_updated']).replace('Z','+00:00'))
            factor = {'kW':1, 'W':.001}[r['unit']]
            if stamp.tzinfo and 0 <= t-stamp.timestamp() <= 900 and accounting.number(r['value']):
                seen[stamp.timestamp()] = r['value']*factor
        except (KeyError, TypeError, ValueError, AttributeError):
            continue
    return seen.items()


def report(db, day):
    history = accounting.read(db)
    imp, exp = (meter(history['streams'][key]) for key in ('gridImport','gridExport'))
    now = int(time.time())
    end = finance.boundary(day)
    start = finance.boundary(day-90*DAY)
    series = {key: [] for key in ('soc','charge','discharge','load','meter2','import','export')}
    for t, key, value in db.execute(
            'SELECT time,metric,value FROM foxcloud_samples WHERE time BETWEEN ? AND ? ORDER BY time',
            (start-MAX_GAP, max(now,end+MAX_GAP))):
        if key in series and accounting.number(value):
            series[key].append((t, value))
    print('90 accounting days ending', day, '23:30 UK | timestamps below in UTC')
    for label, left in [('Selected day',finance.boundary(day-DAY)), ('History',start)]:
        screen(label+' Fox sampled grid export', series['export'], 1, left, end)
        screen(label+' Octopus half-hour average (slot start)', exp.items(), 2, left, end)
    if now > end:
        screen('Since selected day Fox grid export', series['export'], 1, end, now)
        screen('Since selected day Octopus average', exp.items(), 2, end, now)
    screen('Home Assistant unique Fox reports', snapshot_exports(db,start,now), 1, start, now)
    print('Samples can miss peaks. No VPP attribution or compliance verdict.')
    night, afternoon, idle = [], [], []
    for offset in range(90):
        stop = finance.boundary(day-offset*DAY)
        morning = stop-18*3600
        for label, first, last, group in [
                ('Overnight', finance.boundary(day-(offset+1)*DAY), morning, night),
                ('05:30–23:30', morning, stop, None),
                ('15:30–23:30', stop-8*3600, stop, afternoon),
                ('23:00–23:30', stop-1800, stop, None)]:
            if group is None and offset:
                continue
            row = block(series, imp, exp, first, last)
            if not offset:
                print(label, {k:round(v,3) for k,v in row.items()} if row else 'Incomplete coverage')
            if row and group is not None:
                group.append(row)
        for t in range(morning, stop, 1800):
            r = block(series, imp, exp, t, t+1800)
            if r and r['charge']+r['discharge'] < .01 and r['startPct']==r['endPct']:
                idle.append(r['difference']*2000)
    print('Energy in kWh. Difference = Fox battery net minus inferred site net.')
    for rows, sign, name in [(night,-1,'Charging input'),(afternoon,1,'Discharge delivered')]:
        count, ratio = calibrate(rows,sign)
        print(name, count, 'qualifying windows | median Wh per SOC point',
              round(1000*ratio,2) if ratio else 'pending')
        if ratio:
            print('  5–100% extrapolated kWh',round(95*ratio,3))
    print('Idle site imbalance W (includes sampling error)', len(idle), 'slots',
          round(median(idle),1) if len(idle)>=5 else 'pending')
    print('Stored capacity, separate efficiencies and standby draw cannot be isolated from these flows.')


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('day', type=date.fromisoformat)
    args = parser.parse_args()
    with sqlite3.connect('file:/data/readings.sqlite3?mode=ro', uri=True) as db:
        db.execute('BEGIN')
        report(db, args.day)
