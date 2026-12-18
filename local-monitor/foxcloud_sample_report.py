"""Sample coverage and nominal SoC-adjusted energy gap, never verified losses."""
import financial_adapter as finance

NOMINAL_KWH=10.0 # User's nominal battery model; not a calibrated capacity.
MIN_COVERAGE=.95


def report(history):
    daily={}
    for r in history.get('foxcloudDaily',[]):
        daily.setdefault(r['day'],{})[r['metric']]=r['kwh']
    export=finance.index(history['streams']['gridExport'])
    rate=finance.index(history['tariffs']['export'])
    days=[]
    for entry in history.get('foxcloudSampleDays',[]):
        data=entry['summary'];date=entry['day'];e=daily.get(date,{})
        start=data.get('socStart');end=data.get('socEnd')
        gap=e['charge']-e['discharge']-NOMINAL_KWH*(end-start)/100 if start is not None and end is not None and 'charge' in e and 'discharge' in e else None
        power={key:dict(**v,coverage=v['coverageSeconds']/data['expectedSeconds']) for key,v in data['power'].items()}
        overlap=[]
        for slot,info in data['dischargeSlots'].items():
            s=int(slot);m=export.get(s);p=rate.get(s)
            if info['seconds']>=1800*MIN_COVERAGE and info['kwh']>=.02 and m and p and m['end']==p['end']==(s+1800)*1000 and m['value']>0:
                overlap.append((m['value'],m['value']*p['pence']/100))
        days.append(dict(day=date,power=power,socStart=start,socEnd=end,quality=data['quality'],
                         nominalAdjustedGapKwh=gap,overlapIntervals=len(overlap),
                         overlapExportKwh=sum(v[0] for v in overlap) if overlap else None,
                         overlapExportGbp=sum(v[1] for v in overlap) if overlap else None))
    def summarize(rows):
        def total(key):
            x=[d[key] for d in rows if d[key] is not None]
            return dict(value=sum(x) if x else None,days=len(x))
        power={}
        for name in ('charge','discharge','import','export','load','pv','meter2','generation'):
            x=[d['power'][name]['kwh'] for d in rows if name in d['power'] and d['power'][name]['coverage']>=MIN_COVERAGE and d['power'][name]['kwh'] is not None]
            power[name]=dict(kwh=sum(x) if x else None,days=len(x))
        return dict(days=len(rows),power=power,nominalAdjustedGap=total('nominalAdjustedGapKwh'),
                    overlapExport=total('overlapExportKwh'),overlapRevenue=total('overlapExportGbp'),
                    overlapIntervals=sum(d['overlapIntervals'] for d in rows))
    months=sorted({r['day'][:7] for r in days},reverse=True)
    return dict(quality='instantaneous_sample_estimates',nominalCapacityKwh=NOMINAL_KWH,days=days,
                months=[dict(month=m,**summarize([d for d in days if d['day'].startswith(m)])) for m in months],
                lifetime=summarize(days),verifiedBatteryLossKwh=None,verifiedBatteryExportGbp=None)
