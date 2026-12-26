"""Read-only grid export observations. No inference of dispatch or compliance."""
from datetime import datetime
import sqlite3
from zoneinfo import ZoneInfo

import accounting
from battery_audit import LIMIT, meter

UK = ZoneInfo('Europe/London')


def local(t):
    return datetime.fromtimestamp(t, UK).isoformat(timespec='seconds')


def report(db, now):
    history = accounting.read(db)
    exports = meter(history['streams']['gridExport'])
    posted = {r['day'] for r in history['billCredits'] if r['kind']=='charge-pack'}
    days = {}
    rows = []

    def observe(t, kind, kw, context):
        stamp = local(t)
        key = stamp[:10]
        day = days.setdefault(key, dict(fox=0, meter=0, foxHigh=0, meterHigh=0,
                                        credit=key in posted))
        day[kind] += 1
        day[kind+'Peak'] = max(day.get(kind+'Peak',0),kw)
        if kw > LIMIT:
            day[kind+'High'] += 1
            rows.append(dict(time=stamp, source=kind, kw=kw, credit=day['credit'],
                             slotKwh=exports.get(t//1800*1800), **context))

    for t,kwh in exports.items():
        if t+1800 <= now:
            observe(t,'meter',2*kwh,{})
    for t,kw in db.execute("SELECT time,value FROM foxcloud_samples WHERE metric='export' AND time<=? ORDER BY time",(now,)):
        if not accounting.number(kw) or kw < 0:
            continue
        context = {}
        if kw > LIMIT:
            values = dict(db.execute("SELECT metric,value FROM foxcloud_samples WHERE time=? AND metric IN ('meter2','discharge','load','soc')",(t,)))
            context = {k:v for k,v in values.items() if accounting.number(v)}
            if 'meter2' in context:
                context['solar'] = -context.pop('meter2')
        observe(t,'fox',kw,context)
    return dict(limit=LIMIT,days=days,rows=rows)


def view(directory, now):
    uri = (directory/'readings.sqlite3').resolve().as_uri()+'?mode=ro'
    with sqlite3.connect(uri,uri=True,timeout=2) as db:
        db.execute('BEGIN')
        return report(db,now)
