"""Advisory prices only. Never edit a frozen strategy or its score."""
from datetime import datetime
import math
from solar_report import UK, slots


def daytime(day):
    return [t for t in slots(day) if '05:30'<=datetime.fromtimestamp(t,UK).strftime('%H:%M')<'23:30']


def tail_only(times,prices):
    return (len(times)==36 and times[-1] not in prices
            and datetime.fromtimestamp(times[-1],UK).strftime('%H:%M')=='23:00'
            and all(t in prices for t in times[:-1]))


def refresh_today(store,now,region,fetch):
    day=now.astimezone(UK).date()
    times=daytime(day)
    if now.timestamp()>=times[-1]+1800:
        return
    prices=fetch(times,region)
    if all(t in prices and math.isfinite(prices[t]) for t in times):
        with store:
            store.execute('CREATE TABLE IF NOT EXISTS advisory_prices(t INTEGER PRIMARY KEY,region TEXT,p REAL)')
            store.executemany('INSERT OR REPLACE INTO advisory_prices VALUES (?,?,?)',
                              [(t,region,prices[t]) for t in times])


def current(store,day,plan):
    prices=dict(plan.get('agilePrices',{}))
    if store.execute("SELECT 1 FROM sqlite_master WHERE name='advisory_prices'").fetchone():
        times=daytime(day)
        for t,p in store.execute('SELECT t,p FROM advisory_prices WHERE region=? AND t BETWEEN ? AND ?',
                                 (plan.get('region','E'),times[0],times[-1])):
            prices[str(t)]=p
    return prices
