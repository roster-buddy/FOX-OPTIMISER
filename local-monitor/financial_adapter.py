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


def civil_start(day):
    # London midnight is 30 minutes after the preceding accounting boundary.
    return boundary(day-timedelta(days=1))+1800


SUPPLIER_KEYS=('gbp','homeLowGbp','homeStandardGbp','evLowGbp','evStandardGbp',
               'homeLowKwh','homeStandardKwh','evLowKwh','evStandardKwh')


def supplier_range(estimates,start,end):
    slots=[estimates.get(t) for t in range(start,end,1800)]
    usable=[r for i,r in enumerate(slots) if r and r['end']==(start+(i+1)*1800)*1000]
    result=dict(intervals=len(usable),expected=len(slots))
    complete=len(usable)==len(slots) and bool(slots)
    for key in SUPPLIER_KEYS:
        result[key]=sum(r[key] for r in usable) if complete else None
    result['standingGbp']=sum(r['standingGbp'] for r in usable) if complete and all(r['standingGbp'] is not None for r in usable) else None
    result['homeGbp']=result['homeLowGbp']+result['homeStandardGbp'] if complete else None
    result['evGbp']=result['evLowGbp']+result['evStandardGbp'] if complete else None
    result['homeKwh']=result['homeLowKwh']+result['homeStandardKwh'] if complete else None
    result['evKwh']=result['evLowKwh']+result['evStandardKwh'] if complete else None
    return result


def index(rows):
    return {int(row['start']/1000): row for row in rows}


def daily_meter(history, now):
    streams, tariffs = history['streams'], history['tariffs']
    inputs = {d: (index(streams[key]), index(tariffs[d])) for d,key in
              [('import','gridImport'), ('export','gridExport')]}
    estimates=index(history.get('supplierEstimates',[]))
    standing_by_day = {}
    for item in history.get('standingCharges',[]):
        d = london_date(item['start']/1000).isoformat()
        # Only complete provider civil days; don't count partial batches as a daily charge.
        if london_date((item['end']-1)/1000).isoformat()!=d or not 23*3600000 <= item['end']-item['start'] <= 25*3600000:
            continue
        standing_by_day.setdefault(d,[]).append(item['gbp'])
    credits_by_day = {}
    pending_by_day = {}
    for item in history.get('billCredits',[]):
        credits_by_day[(item['day'],item['kind'])] = credits_by_day.get((item['day'],item['kind']),0)+item['gbp']
    for item in history.get('pendingBillCredits',[]):
        pending_by_day[item['day']]=pending_by_day.get(item['day'],0)+item['gbp']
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
        row['chargePackCreditGbp']=credits_by_day.get((row['day'],'charge-pack'))
        row['octopointsCreditGbp']=credits_by_day.get((row['day'],'octopoints'))
        row['weekendHappyHourCreditGbp']=credits_by_day.get((row['day'],'weekend-happy-hour'))
        credit_values=[row[k] for k in ('chargePackCreditGbp','octopointsCreditGbp','weekendHappyHourCreditGbp') if row[k] is not None]
        row['accountCreditGbp']=sum(credit_values) if credit_values else None
        row['pendingAccountCreditGbp']=pending_by_day.get(row['day'])
        # Supplier estimates remain distinct from the verified P&L and never
        # populate measured device streams or the battery cost ledger.
        supplier=supplier_range(estimates,start,end)
        row['supplierEstimate']=supplier
        estimated_standing=supplier_range(estimates,civil_start(day),civil_start(day+timedelta(days=1)))['standingGbp']
        row['estimatedStandingGbp']=estimated_standing
        selected_import=supplier['gbp'] if supplier['gbp'] is not None else inc
        row['importCostSource']='supplier_estimate' if supplier['gbp'] is not None else 'recorded' if inc is not None else None
        net=out-selected_import if selected_import is not None and out is not None else None
        # Include exactly the known rewards posted on this calendar date. Unknown
        # rewards are not inferred, even before a tariff change.
        credit=row['accountCreditGbp']
        row['knownCreditIncludedGbp']=(credit if credit is not None else 0.0) if net is not None else None
        row['netEnergyWithKnownCreditsGbp']=net+row['knownCreditIncludedGbp'] if net is not None else None
        standing_used=row['standingGbp'] if row['standingGbp'] is not None else estimated_standing
        row['standingUsedGbp']=standing_used
        row['netWithStandingAndCreditsGbp']=row['netEnergyWithKnownCreditsGbp']-standing_used if net is not None and standing_used is not None else None
        row['netCostContainsEstimate']=row['importCostSource']=='supplier_estimate' or (row['standingGbp'] is None and estimated_standing is not None)
        result.append(row)
        day += timedelta(days=1)
    return result


def summarize(days):
    result = dict(days=len(days))
    for key in ('pnlGbp','exportVs12pGbp','standingGbp','chargePackCreditGbp','octopointsCreditGbp','weekendHappyHourCreditGbp','accountCreditGbp','pendingAccountCreditGbp','estimatedStandingGbp','knownCreditIncludedGbp','netEnergyWithKnownCreditsGbp','netWithStandingAndCreditsGbp','standingUsedGbp'):
        vals = [d[key] for d in days if d[key] is not None]
        result[key] = sum(vals) if vals else None
        result[key+'Days'] = len(vals)
    result['supplierEstimate']={}
    for key in (*SUPPLIER_KEYS,'homeGbp','evGbp','homeKwh','evKwh'):
        vals=[d['supplierEstimate'][key] for d in days if d['supplierEstimate'][key] is not None]
        result['supplierEstimate'][key]=sum(vals) if vals else None
    result['supplierEstimate']['days']=sum(d['supplierEstimate']['gbp'] is not None for d in days)
    result['supplierEstimate']['intervals']=sum(d['supplierEstimate']['intervals'] for d in days)
    result['estimatedNetDays']=sum(d['netWithStandingAndCreditsGbp'] is not None and d['netCostContainsEstimate'] for d in days)
    result['creditsIncludedInNetWithStandingGbp']=sum(d['knownCreditIncludedGbp'] for d in days if d['netWithStandingAndCreditsGbp'] is not None)
    result['creditsOutsideNetWithStandingGbp']=(round(result['accountCreditGbp']-result['creditsIncludedInNetWithStandingGbp'],2)
                                                if result['accountCreditGbp'] is not None else None)
    for direction in ('import','export'):
        vals = [d[direction]['gbp'] for d in days if d[direction]['gbp'] is not None]
        energies = [d[direction]['kwh'] for d in days if d[direction]['kwh'] is not None]
        result[direction] = dict(gbp=sum(vals) if vals else None, pricedDays=len(vals),
                                 kwh=sum(energies) if energies else None, measuredDays=len(energies))
    return result


def reconcile_statements(history):
    estimates=index(history.get('supplierEstimates',[]))
    meter={k:index(v) for k,v in history['streams'].items()}
    export_rates=index(history['tariffs']['export'])
    output=[]
    for bill in history.get('billPeriods',[]):
        start=civil_start(date.fromisoformat(bill['startDay']))
        end=civil_start(date.fromisoformat(bill['endDay']))
        expected=(end-start)//1800
        supplier=supplier_range(estimates,start,end)
        import_rows=[meter['gridImport'].get(t) for t in range(start,end,1800)]
        export_rows=[meter['gridExport'].get(t) for t in range(start,end,1800)]
        export_prices=[export_rates.get(t) for t in range(start,end,1800)]
        incoming=sum(r['value'] for r in import_rows) if all(import_rows) else None
        outgoing=sum(r['value'] for r in export_rows) if all(export_rows) else None
        revenue=sum(r['value']*p['pence']/100 for r,p in zip(export_rows,export_prices)) if all(export_rows) and all(export_prices) else None
        comparisons=dict(importKwh=incoming,importGbp=supplier['gbp'],exportKwh=outgoing,
                         exportGbp=revenue,standingGbp=supplier['standingGbp'])
        diffs={key:round(val-bill[key],6) if val is not None else None for key,val in comparisons.items()}
        # Bills round kWh to 0.1 and prices to pennies. A match is a comparison
        # of aggregate values, never proof of each underlying interval.
        checks={k:None if v is None else abs(v)<= (0.11 if k.endswith('Kwh') else 0.05) for k,v in diffs.items()}
        output.append(dict(**bill,expectedIntervals=expected,supplierIntervals=supplier['intervals'],
                           estimated=comparisons,differences=diffs,matches=checks,
                           aggregateMatches=all(v is True for v in checks.values())))
    return output


def report(history, now):
    days = daily_meter(history, now)
    months = sorted({d['day'][:7] for d in days}, reverse=True)
    from collections import Counter
    earlier=Counter()
    for item in history.get('billCredits',[]):
        if item['kind']=='weekend-happy-hour' and item['day']<INSTALLATION.isoformat():
            earlier[item['day']]+=item['gbp']
    return dict(earlierHappyHourGbp=dict(earlier),installation=INSTALLATION.isoformat(), days=days,
                months=[dict(month=m, **summarize([d for d in days if d['day'].startswith(m)])) for m in months],
                lifetime=summarize(days), baselinePence=12, targetGbp=4800,
                statements=reconcile_statements(history),creditConflicts=history.get('creditConflicts',[]),
                credits=dict(gbp=summarize(days)['accountCreditGbp'], pendingGbp=summarize(days)['pendingAccountCreditGbp'], reason='Posted Charge Pack, Weekend Happy Hour and redeemed points credits are included on matched days, regardless of billing-document issuance. Held and reversed credits are excluded.'),
                battery=dict(verifiedSavingsGbp=None, remainingGbp=None,
                             knownChargePackRewardsGbp=summarize(days)['chargePackCreditGbp'],
                             reason='House-only flows, verified battery charge costs and opening energy inventory are not yet available.'))
