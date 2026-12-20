"""Read-only combined solar/battery investment recovery (conditional estimate).

Account for the actual metered export once, avoided peak-price household energy,
and estimated cost of grid energy entering the battery. Keep actual bill and
strict verified battery-only ledgers independent. No device write operations.
"""
from datetime import datetime, timedelta
import math
import json

import financial_adapter as finance
from battery_demo import rate_weights, home_rate
from foxcloud_samples import integrate, uk_offset

TARGET = 4800
QUALITY = 'estimated_system_recovery'
MIN_COVERAGE = .95
FIELDS = ('batteryHouseKwh', 'solarHouseKwh', 'gridChargeKwh', 'batteryExportKwh',
          'otherExportKwh', 'evExcludedKwh', 'batteryHouseGrossGbp', 'solarHouseGrossGbp',
          'gridChargeCostGbp', 'batteryExportGbp', 'otherExportGbp', 'exportGbp', 'recoveryGbp')
ASSUMPTIONS = [
    'Combined solar and battery investment recovery, not a verified battery-only return or actual bill.',
    'Household battery energy avoided uses observed historical Home billing rates. With zero Home imports, the regular cheap window uses its dated low rate; outside that window the low rate is a conservative benchmark unless the tariff is known. Charging uses observed Home import costs.',
    'FoxCloud power samples are treated as AC-equivalent estimates. Charging up to Home-billed meter import is allocated to grid charging; metered export up to discharge is attributed to battery first. Remaining export is counted once as other (typically solar) export.',
    'Supplier EV-billed intervals or intervals with observed Ohme power receive no household benefit. Absence of EV evidence does not establish physical EV exclusion.',
    'Third-party solar-to-house is reported separately, not added to recovery. The negative external meter 2 reading is a candidate source only where the meter and load approximately reconcile.',
    'Charging debits use energy acquired, not discharged energy; this includes observed charging losses over time but cannot validate conversion efficiency. Opening/closing storage inventory is unvalued.',
    'Known Charge Pack rewards are added once on their provider posting date, including dates with missing energy data. No future rewards are assumed. Ordinary household grid purchases, EV billing costs and standing charges stay outside recovery. No separate solar opportunity debit when counting all actual solar earnings in combined system recovery.',
    'All priced Octopus meter exports are counted independently, even with no battery samples. Partial dates may omit battery costs or benefits; no extrapolation or break-even prediction.',
]


def covered(sample):
    return (sample is not None and len(sample) == 2 and
            all(math.isfinite(v) for v in sample) and sample[0] >= 0 and
            sample[1] >= 1800 * MIN_COVERAGE)


def avoidance_rate(slot, estimate, rates):
    if estimate['homeLowKwh'] + estimate['homeStandardKwh'] > 0:
        return home_rate(slot,estimate,rates)[0], True
    day=finance.london_date(slot).isoformat()
    seconds=(slot+uk_offset(slot))%86400
    # Known regular cheap period; extra daytime smart eligibility is unknown
    # if the supplier had no household import to price.
    return rates.get((day,'Low')), seconds>=23*3600+1800 or seconds<5*3600+1800


def observed_ev_slots(db):
    # Positive recent charger power is evidence of EV load, not proof of
    # absence from zero/missing/stale readings. Preserve all device settings.
    result=set()
    if not db.execute("SELECT name FROM sqlite_master WHERE type='table' AND name='snapshots'").fetchone():
        return result
    for t,payload in db.execute('SELECT time,payload FROM snapshots'):
        try:
            data=json.loads(payload)
            r=data['readings']['ev_power']
            v=float(r['value'])
            scale={'w':.001,'kw':1}.get(str(r.get('unit')).lower())
            stamp=r.get('last_reported') or r.get('last_updated')
            reported=datetime.fromisoformat(stamp.replace('Z','+00:00'))
            if reported.tzinfo is None:
                continue
            at=reported.timestamp()
            if data.get('connected') and scale is not None and math.isfinite(v) and v*scale>.05 and 0<=t-at<=1200:
                result.add(int(t//1800)*1800)
        except (KeyError,TypeError,ValueError,OverflowError,AttributeError):
            continue
    return result


def slot_value(slot, charge, discharge, pv, load, incoming, outgoing, price, estimate, rates, ev_observed=False):
    if not covered(charge) or not covered(discharge):
        return None
    if any(row is None or row['end'] != (slot+1800)*1000
           for row in (incoming, outgoing, price, estimate)):
        return None
    c, d = charge[0], discharge[0]
    imp, exp, export_rate = incoming['value'], outgoing['value'], price['pence']/100
    home_import = estimate['homeLowKwh'] + estimate['homeStandardKwh']
    ev = estimate['evLowKwh'] + estimate['evStandardKwh']
    if not all(math.isfinite(v) for v in (imp, exp, export_rate, home_import, ev)):
        return None
    if min(imp, exp, home_import, ev) < 0 or abs(home_import+ev-imp) > .00001:
        return None
    grid_charge = min(c, home_import)
    from_battery = min(d, exp)
    battery_site = d-from_battery
    ev_active = ev > 0 or ev_observed
    house = 0.0 if ev_active else battery_site
    other_export = exp-from_battery
    rate, rate_confirmed = avoidance_rate(slot,estimate,rates)
    cost_rate, _ = home_rate(slot, estimate, rates)
    # Home-rate estimates are available for a positive Home import.
    if grid_charge > 0 and (cost_rate is None or not math.isfinite(cost_rate)):
        return None

    # Direct PV-to-house must not be inferred from a potentially unsupported
    # zero PV sensor. Use independent load and PV channels only when the
    # energy boundary approximately balances against the utility meter.
    solar = 0.0
    solar_known = ev_active  # deliberately exclude all household credit here
    if not ev_active and covered(pv) and covered(load):
        p, l = pv[0], load[0]
        mismatch = abs(p+d+imp-l-c-exp)
        tolerance = max(.05, .10*max(p+d+imp, l+c+exp))
        if mismatch <= tolerance:
            solar = min(max(0.0, p-max(0.0,c-grid_charge)-other_export),
                        max(0.0, l-battery_site-max(0.0,home_import-grid_charge)))
            solar_known = True
    rate_available=rate is not None and math.isfinite(rate)
    house_value = house*rate if house and rate_available else 0.0
    solar_value = solar*rate if solar and rate_available else 0.0
    if solar and not rate_available:
        solar_known=False
    cost = grid_charge*cost_rate if grid_charge else 0.0
    revenue = exp*export_rate
    battery_revenue = from_battery*export_rate
    return dict(batteryHouseKwh=house, solarHouseKwh=solar, gridChargeKwh=grid_charge,
                batteryExportKwh=from_battery, otherExportKwh=other_export,
                evExcludedKwh=battery_site if ev_active else 0.0,
                batteryHouseGrossGbp=house_value, solarHouseGrossGbp=solar_value,
                gridChargeCostGbp=cost, batteryExportGbp=battery_revenue,
                otherExportGbp=revenue-battery_revenue, exportGbp=revenue,
                recoveryGbp=house_value+revenue-cost,
                solarKnown=solar_known, evBilled=ev>0,evObserved=ev_observed,
                rateUncertain=house>0 and not (rate_confirmed and rate_available),
                rateMissing=house>0 and not rate_available)


def aggregate(days):
    used = [d for d in days if d['matchedIntervals'] or d['exportIntervals'] or d.get('rewardCount',0)]
    return dict(days=len(days), matchedDays=sum(d['matchedIntervals']>0 for d in used),
                exportDays=sum(d['exportIntervals']>0 for d in used),
                rewardDays=sum(d.get('rewardCount',0)>0 for d in used),
                rewardCount=sum(d.get('rewardCount',0) for d in used),
                chargePackRewardGbp=sum(d.get('chargePackRewardGbp',0) for d in days),
                exportIntervals=sum(d['exportIntervals'] for d in used),
                uncertainRateIntervals=sum(d['uncertainRateIntervals'] for d in used),
                missingRateIntervals=sum(d['missingRateIntervals'] for d in used),
                completeDays=sum(d['complete'] for d in used),
                expectedIntervals=sum(d['expectedIntervals'] for d in days),
                matchedIntervals=sum(d['matchedIntervals'] for d in used),
                solarKnownIntervals=sum(d['solarKnownIntervals'] for d in used),
                **{k: sum(d[k] for d in used) if used else None for k in FIELDS})


def report(db, history, now):
    last = finance.london_date(now)
    if finance.boundary(last)>now:
        last -= timedelta(days=1)
    first = finance.INSTALLATION
    days = []
    rewards={}
    for item in history.get('billCredits',[]):
        if item.get('kind')=='charge-pack' and math.isfinite(item['gbp']):
            rewards.setdefault(item['day'],[]).append(item['gbp'])
    if last >= first:
        start, end = finance.boundary(first-timedelta(days=1)), finance.boundary(last)
        windows = {}
        for metric in ('charge','discharge','pv','load','meter2'):
            points = db.execute('SELECT time,value FROM foxcloud_samples WHERE metric=? AND time>=? AND time<? ORDER BY time',
                                (metric,start-450,end+450)).fetchall()
            _, _, windows[metric] = integrate(points,start,end,slots=True)
        ev_slots=observed_ev_slots(db)
        estimates = finance.index(history.get('supplierEstimates',[]))
        rates = rate_weights(estimates)
        incoming = finance.index(history['streams']['gridImport'])
        outgoing = finance.index(history['streams']['gridExport'])
        prices = finance.index(history['tariffs']['export'])
        day = first
        while day<=last:
            lo, hi = finance.boundary(day-timedelta(days=1)), finance.boundary(day)
            rows = []
            export_values=[]
            fox_count=import_count=export_count=estimate_count=0
            for t in range(lo,hi,1800):
                out,price=outgoing.get(t),prices.get(t)
                incoming_row,estimate=incoming.get(t),estimates.get(t)
                end_ms=(t+1800)*1000
                fox_count+=covered(windows['charge'].get(t)) and covered(windows['discharge'].get(t))
                import_count+=bool(incoming_row and incoming_row['end']==end_ms)
                export_count+=bool(out and out['end']==end_ms)
                estimate_count+=bool(estimate and estimate['end']==end_ms)
                if out and price and out['end']==price['end']==(t+1800)*1000 and math.isfinite(out['value']) and math.isfinite(price['pence']) and out['value']>=0:
                    export_values.append(out['value']*price['pence']/100)
                # Third-party AC solar: signed negative meter 2 is a candidate,
                # not a validated PV reading. Per-slot balance gates credit.
                m=windows['meter2'].get(t)
                solar=windows['pv'].get(t)
                if m is not None and m[0]<=0 and m[1]>=1800*MIN_COVERAGE:
                    solar=[-m[0],m[1]]
                result = slot_value(t,windows['charge'].get(t),windows['discharge'].get(t),solar,windows['load'].get(t),
                                    incoming.get(t),out,price,estimates.get(t),rates,t in ev_slots)
                if result is not None:
                    rows.append(result)
            expected = (hi-lo)//1800
            solar_known = sum(r['solarKnown'] for r in rows)
            reward_lines=rewards.get(day.isoformat(),[])
            reward=sum(reward_lines)
            available=bool(rows or export_values or reward_lines)
            totals={k:sum(r[k] for r in rows) if available else None for k in FIELDS}
            if available:
                totals['exportGbp']=sum(export_values)
                totals['recoveryGbp']=totals['batteryHouseGrossGbp']+totals['exportGbp']-totals['gridChargeCostGbp']+reward
            uncertain=sum(r['rateUncertain'] for r in rows)
            missing=sum(r['rateMissing'] for r in rows)
            days.append(dict(day=day.isoformat(),expectedIntervals=expected,matchedIntervals=len(rows),
                             exportIntervals=len(export_values),foxIntervals=fox_count,meterImportIntervals=import_count,
                             meterExportIntervals=export_count,supplierIntervals=estimate_count,
                             rewardCount=len(reward_lines),chargePackRewardGbp=reward,uncertainRateIntervals=uncertain,missingRateIntervals=missing,
                             solarKnownIntervals=solar_known,evBilledIntervals=sum(r['evBilled'] for r in rows),
                             evObservedIntervals=sum(r['evObserved'] for r in rows),
                             complete=len(rows)==expected and len(export_values)==expected and uncertain==0,
                             **totals))
            day += timedelta(days=1)
    months = sorted({d['day'][:7] for d in days},reverse=True)
    return dict(quality=QUALITY, installation=first.isoformat(), targetGbp=TARGET,
                assumptions=ASSUMPTIONS, days=days,
                months=[dict(month=m,**aggregate([d for d in days if d['day'].startswith(m)])) for m in months],
                lifetime=aggregate(days), forecast=None, verifiedEvExclusion=False)
