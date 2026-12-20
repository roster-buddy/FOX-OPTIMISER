"""Read-only combined solar/battery investment recovery (conditional estimate).

Account for the actual metered export once, avoided peak-price household energy,
and estimated cost of grid energy entering the battery. Keep actual bill and
strict verified battery-only ledgers independent. No device write operations.
"""
from collections import defaultdict
from datetime import timedelta
import math

import financial_adapter as finance
from battery_demo import rate_weights, home_rate
from foxcloud_samples import integrate

TARGET = 4800
QUALITY = 'estimated_system_recovery'
MIN_COVERAGE = .95
FIELDS = ('batteryHouseKwh', 'solarHouseKwh', 'gridChargeKwh', 'batteryExportKwh',
          'otherExportKwh', 'evExcludedKwh', 'batteryHouseGrossGbp', 'solarHouseGrossGbp',
          'gridChargeCostGbp', 'batteryExportGbp', 'otherExportGbp', 'exportGbp', 'recoveryGbp')
ASSUMPTIONS = [
    'Combined solar and battery investment recovery, not a verified battery-only return or actual bill.',
    'Household energy avoided is valued at the observed historical Home Standard (peak) rate for the civil day, even if delivered in a cheap window. Grid charging is debited at the historical Home import rate.',
    'FoxCloud power samples are treated as AC-equivalent estimates. Charging up to Home-billed meter import is allocated to grid charging; metered export up to discharge is attributed to battery first. Remaining export is counted once as other (typically solar) export.',
    'Supplier EV-billed intervals receive no household benefit. Absence of an EV billing label does not establish physical EV exclusion; battery energy serving an EV can otherwise be misclassified.',
    'Direct solar-to-house is estimated only if sampled PV/load and the meter reconcile approximately. Unavailable solar-house contributions are omitted and coverage flagged.',
    'Charging debits use energy acquired, not discharged energy; this includes observed charging losses over time but cannot validate conversion efficiency. Opening/closing storage inventory is unvalued.',
    'No standing charge, ordinary household grid purchases, EV billing costs or Charge Pack rewards enter recovery. Rewards remain in the bill ledger. No separate solar opportunity debit when counting all actual solar earnings in combined system recovery.',
    'Only matched intervals contribute; partial dates may omit both costs and benefits. No extrapolation or break-even prediction from incomplete estimates.',
]


def covered(sample):
    return (sample is not None and len(sample) == 2 and
            all(math.isfinite(v) for v in sample) and sample[0] >= 0 and
            sample[1] >= 1800 * MIN_COVERAGE)


def slot_value(slot, charge, discharge, pv, load, incoming, outgoing, price, estimate, rates):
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
    house = 0.0 if ev > 0 else battery_site
    other_export = exp-from_battery
    peak = rates.get((finance.london_date(slot).isoformat(), 'Standard'))
    cost_rate, _ = home_rate(slot, estimate, rates)
    # Home-rate estimates are available for a positive Home import.
    if grid_charge > 0 and (cost_rate is None or not math.isfinite(cost_rate)):
        return None

    # Direct PV-to-house must not be inferred from a potentially unsupported
    # zero PV sensor. Use independent load and PV channels only when the
    # energy boundary approximately balances against the utility meter.
    solar = 0.0
    solar_known = ev > 0  # deliberately exclude all household credit here
    if ev == 0 and covered(pv) and covered(load):
        p, l = pv[0], load[0]
        mismatch = abs(p+d+imp-l-c-exp)
        tolerance = max(.05, .10*max(p+d+imp, l+c+exp))
        if mismatch <= tolerance:
            solar = min(max(0.0, p-max(0.0,c-grid_charge)-other_export),
                        max(0.0, l-battery_site-max(0.0,home_import-grid_charge)))
            solar_known = True
    if house+solar > 0 and (peak is None or not math.isfinite(peak)):
        return None
    house_value = house*peak if house else 0.0
    solar_value = solar*peak if solar else 0.0
    cost = grid_charge*cost_rate if grid_charge else 0.0
    revenue = exp*export_rate
    battery_revenue = from_battery*export_rate
    return dict(batteryHouseKwh=house, solarHouseKwh=solar, gridChargeKwh=grid_charge,
                batteryExportKwh=from_battery, otherExportKwh=other_export,
                evExcludedKwh=battery_site if ev > 0 else 0.0,
                batteryHouseGrossGbp=house_value, solarHouseGrossGbp=solar_value,
                gridChargeCostGbp=cost, batteryExportGbp=battery_revenue,
                otherExportGbp=revenue-battery_revenue, exportGbp=revenue,
                recoveryGbp=house_value+solar_value+revenue-cost,
                solarKnown=solar_known, evBilled=ev>0)


def aggregate(days):
    used = [d for d in days if d['matchedIntervals']]
    return dict(days=len(days), matchedDays=len(used),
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
    if last >= first:
        start, end = finance.boundary(first-timedelta(days=1)), finance.boundary(last)
        windows = {}
        for metric in ('charge','discharge','pv','load'):
            points = db.execute('SELECT time,value FROM foxcloud_samples WHERE metric=? AND time>=? AND time<? ORDER BY time',
                                (metric,start-450,end+450)).fetchall()
            _, _, windows[metric] = integrate(points,start,end,slots=True)
        estimates = finance.index(history.get('supplierEstimates',[]))
        rates = rate_weights(estimates)
        incoming = finance.index(history['streams']['gridImport'])
        outgoing = finance.index(history['streams']['gridExport'])
        prices = finance.index(history['tariffs']['export'])
        day = first
        while day<=last:
            lo, hi = finance.boundary(day-timedelta(days=1)), finance.boundary(day)
            rows = []
            for t in range(lo,hi,1800):
                result = slot_value(t,*(windows[m].get(t) for m in ('charge','discharge','pv','load')),
                                    incoming.get(t),outgoing.get(t),prices.get(t),estimates.get(t),rates)
                if result is not None:
                    rows.append(result)
            expected = (hi-lo)//1800
            solar_known = sum(r['solarKnown'] for r in rows)
            days.append(dict(day=day.isoformat(),expectedIntervals=expected,matchedIntervals=len(rows),
                             solarKnownIntervals=solar_known, evBilledIntervals=sum(r['evBilled'] for r in rows),
                             complete=len(rows)==expected and solar_known==expected,
                             **{k: sum(r[k] for r in rows) if rows else None for k in FIELDS}))
            day += timedelta(days=1)
    months = sorted({d['day'][:7] for d in days},reverse=True)
    return dict(quality=QUALITY, installation=first.isoformat(), targetGbp=TARGET,
                assumptions=ASSUMPTIONS, days=days,
                months=[dict(month=m,**aggregate([d for d in days if d['day'].startswith(m)])) for m in months],
                lifetime=aggregate(days), forecast=None, verifiedEvExclusion=False)
