"""Compare counter movement with Fox power over actual counter report times."""
from datetime import date, datetime
from zoneinfo import ZoneInfo
import sqlite3
from energy_crosscheck import counters, civil_start, DAY, integrate

UK = ZoneInfo('Europe/London')


def intervals(series, power, soc):
    stamps = sorted(series)
    def nearest(t):
        s = min(soc, key=lambda x: abs(x-t), default=None)
        return soc[s] if s is not None and abs(s-t) <= 150 else None
    for a,b in zip(stamps, stamps[1:]):
        delta = series[b]-series[a]
        if delta < 0 or b-a > 900:
            yield a,b,'reset' if delta < 0 else 'gap'
            continue
        values = [integrate(points,a,b) for points in power]
        if any(abs(seconds-(b-a)) > .001 for _,seconds,_ in values):
            yield a,b,'missing power'
            continue
        yield a,b,(delta,values[0][0],values[1][0],nearest(a),nearest(b))


def trace(db, day):
    end = civil_start(day+DAY)-1800
    def clock(t):
        return datetime.fromtimestamp(t,UK).strftime('%H:%M:%S')
    def samples(key):
        return db.execute('SELECT time,value FROM foxcloud_samples WHERE metric=? AND time BETWEEN ? AND ? ORDER BY time',
                          (key,end-19*3600,end+1800)).fetchall()
    power = [samples(k) for k in ('charge','discharge')]
    soc = dict(samples('soc'))
    data = counters(db,day)
    print(day,'UK | reports nearest 23:00 and 23:30')
    for key,series in data.items():
        print(key,*[clock(min(series,key=lambda t:abs(t-edge))) if series else '-' for edge in (end-1800,end)])
    series = {t:v for t,v in data['battery_throughput'].items() if end-18*3600<=t<=end+900}
    print('UK start / end | counter change / charge / discharge kWh | nearest SOC % start / end')
    groups = {k:[] for k in ('charging','discharging','mixed or quiet')}
    skipped = 0
    for a,b,row in intervals(series,power,soc):
        if b>=end-2400:
            print(clock(a),clock(b),row if isinstance(row,str) else ' '.join(
                '-' if v is None else str(round(v,4)) for v in row))
        if isinstance(row,str):
            skipped += 1
            continue
        delta,c,d,_,_ = row
        key = 'charging' if c>=.01 and d<=.001 else 'discharging' if d>=.01 and c<=.001 else 'mixed or quiet'
        groups[key].append((b-a,delta,c,d))
    print('05:30–23:45 | covered minutes / counter change / charge / discharge kWh')
    for key,rows in groups.items():
        if rows:
            seconds,*energy = map(sum,zip(*rows))
            print(key,round(seconds/60,1),*[round(v,3) for v in energy])
    print('Excluded pairs',skipped,'| reports',len(series),'| gaps over 15 min excluded')
    print('Report times may lag measurement. Counter meaning and efficiency unverified.')


if __name__=='__main__':
    import argparse
    parser=argparse.ArgumentParser()
    parser.add_argument('day',type=date.fromisoformat)
    with sqlite3.connect('file:/data/readings.sqlite3?mode=ro',uri=True) as db:
        db.execute('BEGIN')
        trace(db,parser.parse_args().day)
