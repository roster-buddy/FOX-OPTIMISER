"""Read-only financial reporting over dated meter records.

The 12p comparison is a scenario for ALL metered export, not a claim that
export originated from solar or that its marginal gain belongs to the battery.
Only complete periods are summed. No guessed costs or credits.
"""
from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

INSTALLATION = date(2026, 10, 5)
BASELINE_GBP = 0.12
try:
    LONDON = ZoneInfo('Europe/London')
except ZoneInfoNotFoundError:
    LONDON = None


def last_sunday(year, month):
    last = date(year, month+1, 1)-timedelta(days=1)
    return last-timedelta(days=(last.weekday()+1)%7)


def london_date(timestamp):
    dt = datetime.fromtimestamp(timestamp, timezone.utc)
    if LONDON:
        return dt.astimezone(LONDON).date()
    # Alpine's minimal Python image may not ship IANA tzdata. For this
    # installation (2026 onward) use the current UK statutory DST rule.
    start = datetime.combine(last_sunday(dt.year, 3), datetime.min.time(), timezone.utc)+timedelta(hours=1)
    end = datetime.combine(last_sunday(dt.year, 10), datetime.min.time(), timezone.utc)+timedelta(hours=1)
    return (dt+timedelta(hours=int(start <= dt < end))).date()


def boundary(day):
    dt = datetime.combine(day, datetime.min.time())+timedelta(hours=23, minutes=30)
    if LONDON:
        return int(dt.replace(tzinfo=LONDON).timestamp())
    offset = int(last_sunday(day.year, 3) <= day < last_sunday(day.year, 10))
    return int(dt.replace(tzinfo=timezone.utc).timestamp())-3600*offset


def index(rows):
    return {int(row['start']/1000): row for row in rows}


def daily_meter(history, now):
    streams, tariffs = history['streams'], history['tariffs']
    inputs = {d: (index(streams[key]), index(tariffs[d])) for d,key in
              [('import','gridImport'), ('export','gridExport')]}
    standing_by_day = {}
    for item in history.get('standingCharges',[]):
        d = london_date(item['start']/1000).isoformat()
        # Only complete provider civil days; don't count partial batches as a daily charge.
        if london_date((item['end']-1)/1000).isoformat()!=d or not 23*3600000 <= item['end']-item['start'] <= 25*3600000:
            continue
        standing_by_day.setdefault(d,[]).append(item['gbp'])
    credits_by_day = {}
    for item in history.get('billCredits',[]):
        credits_by_day[item['day']] = credits_by_day.get(item['day'],0)+item['gbp']
    last = london_date(now)
    if boundary(last) > now:
        last -= timedelta(days=1)
    day = INSTALLATION
    result = []
    while day <= last:
        start, end = boundary(day-timedelta(days=1)), boundary(day)
        expected = (end-start)//1800
        row = dict(day=day.isoformat(), start=start*1000, end=end*1000, expected=expected)
        for direction,(energy,rates) in inputs.items():
            read_count = price_count = 0
            kwh = cost = 0.0
            for slot in range(start,end,1800):
                meter = energy.get(slot)
                if not meter or meter['end'] != (slot+1800)*1000:
                    continue
                read_count += 1
                kwh += meter['value']
                rate = rates.get(slot)
                if rate and rate['end'] == meter['end']:
                    price_count += 1
                    cost += meter['value']*rate['pence']/100
            row[direction] = dict(intervals=read_count, pricedIntervals=price_count,
                                  kwh=kwh if read_count==expected else None,
                                  gbp=cost if price_count==expected else None)
        inc, out = row['import']['gbp'], row['export']['gbp']
        row['pnlGbp'] = out-inc if inc is not None and out is not None else None
        row['exportVs12pGbp'] = out-BASELINE_GBP*row['export']['kwh'] if out is not None else None
        standing=standing_by_day.get(row['day'],[])
        row['standingGbp']=standing[0] if len(standing)==1 else None
        row['chargePackCreditGbp']=credits_by_day.get(row['day'])
        result.append(row)
        day += timedelta(days=1)
    return result


def summarize(days):
    result = dict(days=len(days))
    for key in ('pnlGbp','exportVs12pGbp','standingGbp','chargePackCreditGbp'):
        vals = [d[key] for d in days if d[key] is not None]
        result[key] = sum(vals) if vals else None
        result[key+'Days'] = len(vals)
    for direction in ('import','export'):
        vals = [d[direction]['gbp'] for d in days if d[direction]['gbp'] is not None]
        energies = [d[direction]['kwh'] for d in days if d[direction]['kwh'] is not None]
        result[direction] = dict(gbp=sum(vals) if vals else None, pricedDays=len(vals),
                                 kwh=sum(energies) if energies else None, measuredDays=len(energies))
    return result


def report(history, now):
    days = daily_meter(history, now)
    months = sorted({d['day'][:7] for d in days}, reverse=True)
    return dict(installation=INSTALLATION.isoformat(), days=days,
                months=[dict(month=m, **summarize([d for d in days if d['day'].startswith(m)])) for m in months],
                lifetime=summarize(days), baselinePence=12, targetGbp=4800,
                credits=dict(gbp=summarize(days)['chargePackCreditGbp'], reason='Only explicitly imported dated Charge Pack credits are counted; missing dates are unknown, not zero.'),
                battery=dict(verifiedSavingsGbp=None, remainingGbp=None,
                             reason='House-only flows, verified battery charge costs and opening energy inventory are not yet available.'))
