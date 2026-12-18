"""Daily inverter totals and independent meter comparisons, not battery profit."""
from datetime import date,timedelta
import financial_adapter as finance

FIELDS=('charge','discharge','load','import','export','generation','pv')


def report(history,now):
    input_rows=history.get('foxcloudDaily',[])
    by_day={}
    for row in input_rows:
        by_day.setdefault(row['day'],{})[row['metric']]=row['kwh']
    meter={d:finance.index(history['streams'][key]) for d,key in
           [('import','gridImport'),('export','gridExport')]}
    day=finance.INSTALLATION
    end=finance.london_date(now)
    days=[]
    while day<end:
        key=day.isoformat()
        values=by_day.get(key,{})
        start=finance.civil_start(day)
        stop=finance.civil_start(day+timedelta(days=1))
        # FoxCloud report dates are assumed to follow the UK installation's
        # civil calendar; independent meter comparison makes mismatches visible.
        row=dict(day=key,energy={k:values.get(k) for k in FIELDS},meter={},differences={})
        for direction in ('import','export'):
            slots=[meter[direction].get(t) for t in range(start,stop,1800)]
            total=sum(r['value'] for r in slots) if slots and all(
                r is not None and r['end']==(start+(i+1)*1800)*1000 for i,r in enumerate(slots)) else None
            row['meter'][direction]=total
            row['differences'][direction]=round(values[direction]-total,6) if total is not None and direction in values else None
        row['chargeMinusDischargeKwh']=round(values['charge']-values['discharge'],6) if 'charge' in values and 'discharge' in values else None
        days.append(row)
        day+=timedelta(days=1)
    def summarize(group):
        totals={}
        for field in FIELDS:
            v=[r['energy'][field] for r in group if r['energy'][field] is not None]
            totals[field]=dict(kwh=sum(v) if v else None,days=len(v))
        net=[r['chargeMinusDischargeKwh'] for r in group if r['chargeMinusDischargeKwh'] is not None]
        comparison={}
        for d in ('import','export'):
            valid=[r for r in group if r['differences'][d] is not None]
            comparison[d]=dict(days=len(valid),
                inverterKwh=sum(r['energy'][d] for r in valid) if valid else None,
                meterKwh=sum(r['meter'][d] for r in valid) if valid else None,
                differenceKwh=sum(r['differences'][d] for r in valid) if valid else None)
        return dict(days=len(group),energy=totals,comparison=comparison,
                    pairedChargeDischargeDays=len(net),chargeMinusDischargeKwh=sum(net) if net else None)
    month_keys=sorted({r['day'][:7] for r in days},reverse=True)
    return dict(quality='foxcloud_daily_report',dateBasis='FoxCloud report date; UK civil day assumed for comparison',
                days=days,months=[dict(month=m,**summarize([r for r in days if r['day'].startswith(m)])) for m in month_keys],
                lifetime=summarize(days),latestRetrievedAt=max((r['retrievedAt'] for r in input_rows),default=None),
                verifiedBatteryLossKwh=None,verifiedBatterySavingsGbp=None)
