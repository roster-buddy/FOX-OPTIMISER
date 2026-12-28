"""Read-only combined solar/battery investment recovery from historical records.

Account for the actual metered export once, avoided peak-price household energy,
and estimated cost of grid energy entering the battery. Keep actual bill and
strict verified battery-only ledgers independent. No device write operations.
"""
from datetime import timedelta
import math

import financial_adapter as finance
from battery_demo import rate_weights, home_rate, reconciled_import
from foxcloud_samples import integrate
from tariff_policy import regular_cheap, avoidance_rate, observed_charging_slots, observed_ev_slots

TARGET = 4800
QUALITY = 'recorded_system_recovery'
MIN_COVERAGE = .95
FIELDS = ('batteryHouseKwh', 'solarHouseKwh', 'gridChargeKwh', 'batteryExportKwh',
          'otherExportKwh', 'evExcludedKwh', 'batteryHouseGrossGbp', 'solarHouseGrossGbp',
          'gridChargeCostGbp', 'batteryExportGbp', 'otherExportGbp', 'exportGbp', 'recoveryGbp',
          'batteryHousePeakKwh', 'batteryHouseCheapKwh', 'batteryHousePeakGbp', 'batteryHouseCheapGbp')
ASSUMPTIONS = [
    'Historical recovery calculated from recorded data only, not a future forecast, verified battery-only return or actual bill. Power-sample integration, flow allocation and supplier cost provenance remain explicitly conditional.',
    'Household battery energy avoided uses the dated Home low rate from 23:30 to 05:30 London time and the dated standard rate otherwise, unless dated Ohme observations identify active dynamic/smart charging. Max Charge never grants an extra cheap half-hour. Unconfirmed daytime peak assumptions are labelled; missing band prices are not replaced by the other band. Charging debits still use observed Home import costs.',
    'FoxCloud power samples are treated as AC-equivalent estimates. Charging up to Home-billed meter import is allocated to grid charging; metered export up to discharge is attributed to battery first. Remaining export is counted once as other (typically solar) export.',
    'Supplier EV-billed intervals or intervals with observed Ohme charging receive no household benefit. Absence of EV evidence does not establish physical EV exclusion.',
    'Third-party solar-to-house is reported separately, not added to recovery. The negative external meter 2 reading is a candidate source only where the meter and load approximately reconcile.',
    'Charging debits use energy acquired, not discharged energy; this includes observed charging losses over time but cannot validate conversion efficiency. Opening/closing storage inventory is unvalued.',
    'Posted Charge Pack rewards, Weekend Happy Hour credits attributed to battery use, and redeemed points are added once on their provider posting date, regardless of billing-document issuance; held or reversed credits are excluded. No future rewards are assumed. Ordinary household grid purchases, EV billing costs and standing charges stay outside recovery. No separate solar opportunity debit when counting all actual solar earnings in combined system recovery.',
    'Confirmed zero export needs no price. Unpriced positive exports are reported in kWh only. All priced Octopus meter exports are counted independently, even with no battery samples. Partial dates may omit battery costs or benefits; no extrapolation or break-even prediction.',
]


def covered(sample):
    return (sample is not None and len(sample) == 2 and
            all(math.isfinite(v) for v in sample) and sample[0] >= 0 and
            sample[1] >= 1800 * MIN_COVERAGE)


def export_rate_gbp(slot, outgoing, price):
    """A measured zero has known zero proceeds even across tariff gaps."""
    end = (slot + 1800) * 1000
    if not outgoing or outgoing['end'] != end:
        return None
    value = outgoing['value']
    if value is None or not math.isfinite(value) or value < 0:
        return None
    if value == 0:
        return 0.0
    if not price or price['end'] != end or price.get('pence') is None:
        return None
    return price['pence'] / 100 if math.isfinite(price['pence']) else None


def slot_value(slot, charge, discharge, pv, load, incoming, outgoing, price, estimate, rates, ev_observed=False, smart_observed=False, max_observed=False):
    if not covered(charge) or not covered(discharge):
        return None
    if any(row is None or row['end'] != (slot+1800)*1000
           for row in (incoming, estimate)):
        return None
    c, d = charge[0], discharge[0]
    export_rate = export_rate_gbp(slot, outgoing, price)
    if export_rate is None:
        return None
    exp = outgoing['value']
    split = reconciled_import(incoming, estimate)
    if split is None:
        return None
    home_import, ev = split
    imp = incoming['value']
    grid_charge = min(c, home_import)
    from_battery = min(d, exp)
    battery_site = d-from_battery
    smart_observed = smart_observed and not max_observed
    ev_active = ev > 0 or ev_observed or smart_observed
    house = 0.0 if ev_active else battery_site
    other_export = exp-from_battery
    rate, rate_confirmed = avoidance_rate(slot,estimate,rates,smart_observed)
    cheap=regular_cheap(slot) or smart_observed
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
                batteryHousePeakKwh=0.0 if cheap else house,
                batteryHouseCheapKwh=house if cheap else 0.0,
                batteryHousePeakGbp=0.0 if cheap else house_value,
                batteryHouseCheapGbp=house_value if cheap else 0.0,
                solarKnown=solar_known, evBilled=ev>0,evObserved=ev_observed,
                regularCheap=regular_cheap(slot),smartCheap=smart_observed and not regular_cheap(slot),
                peakTariff=not cheap,maxObserved=max_observed,
                rateUncertain=house>0 and not (rate_confirmed and rate_available),
                rateMissing=house>0 and not rate_available)


def aggregate(days):
    used = [d for d in days if d['matchedIntervals'] or d['exportIntervals'] or d.get('rewardCount',0)]
    return dict(days=len(days), matchedDays=sum(d['matchedIntervals']>0 for d in used),
                exportDays=sum(d['exportIntervals']>0 for d in used),
                rewardDays=sum(d.get('rewardCount',0)>0 for d in used),
                rewardCount=sum(d.get('rewardCount',0) for d in used),
                chargePackRewardGbp=sum(d.get('chargePackRewardGbp',0) for d in days),
                weekendHappyHourCreditGbp=sum(d.get('weekendHappyHourCreditGbp',0) for d in days),
                octopointsCreditGbp=sum(d.get('octopointsCreditGbp',0) for d in days),
                pendingCreditCount=sum(d.get('pendingCreditCount',0) for d in days),
                pendingChargePackGbp=sum(d.get('pendingChargePackGbp',0) for d in days),
                pendingOctopointsGbp=sum(d.get('pendingOctopointsGbp',0) for d in days),
                pendingCreditGbp=sum(d.get('pendingCreditGbp',0) for d in days),
                importMismatchIntervals=sum(d["importMismatchIntervals"] for d in days),
                unpricedExportKwh=sum(d['unpricedExportKwh'] for d in days),
                exportIntervals=sum(d['exportIntervals'] for d in used),
                uncertainRateIntervals=sum(d['uncertainRateIntervals'] for d in used),
                missingRateIntervals=sum(d['missingRateIntervals'] for d in used),
                completeDays=sum(d['complete'] for d in used),
                expectedIntervals=sum(d['expectedIntervals'] for d in days),
                matchedIntervals=sum(d['matchedIntervals'] for d in used),
                solarKnownIntervals=sum(d['solarKnownIntervals'] for d in used),
                regularCheapIntervals=sum(d['regularCheapIntervals'] for d in used),
                smartCheapIntervals=sum(d['smartCheapIntervals'] for d in used),
                peakTariffIntervals=sum(d['peakTariffIntervals'] for d in used),
                maxChargeIntervals=sum(d['maxChargeIntervals'] for d in used),
                **{k: sum(d[k] for d in used) if used else None for k in FIELDS})


def early_daily_scenario(history, first_sample, today, rates):
    """Separate calendar-day scenario before the first Fox battery sample."""
    if first_sample is None:
        return None
    stop = min(today, finance.london_date(first_sample))
    if stop <= finance.INSTALLATION:
        return None
    streams = history.get('streams', {})
    imports = finance.index(streams.get('gridImport', []))
    exports = finance.index(streams.get('gridExport', []))
    supplier = finance.index(history.get('supplierEstimates', []))
    daily = {}
    for row in history.get('foxcloudDaily', []):
        daily.setdefault(row['day'], {})[row['metric']] = row['kwh']
    rows = []
    day = finance.INSTALLATION
    while day < stop:
        key = day.isoformat()
        start = finance.civil_start(day)
        day += timedelta(days=1)
        data = daily.get(key, {})
        values = [data.get(k) for k in ('charge', 'discharge')]
        row = dict(day=key, scenarioGbp=None)
        rows.append(row)
        if any(v is None or not math.isfinite(v) or v < 0 for v in values):
            row['reason'] = 'missing_or_invalid_energy'
            continue
        end = finance.civil_start(day)
        slots = range(start, end, 1800)
        def measured(index, t):
            item = index.get(t)
            return (item and item.get('measured') and item['start'] == t * 1000
                    and item['end'] == (t + 1800) * 1000 and item['value'] is not None
                    and math.isfinite(item['value']) and item['value'] >= 0)

        if not all(measured(imports, t) and measured(exports, t) for t in slots):
            row['reason'] = 'incomplete_meter_day'
            continue
        export = sum(exports[t]['value'] for t in slots)
        row.update(meterImportKwh=sum(imports[t]['value'] for t in slots),
                   meterExportKwh=export)
        if not all(t in supplier and supplier[t]['start'] == t * 1000
                   and supplier[t]['end'] == (t + 1800) * 1000
                   and reconciled_import(imports[t], supplier[t]) is not None for t in slots):
            row['reason'] = 'missing_or_mismatched_supplier_split'
            continue
        bands = finance.supplier_range(supplier, start, end)
        charge, discharge = values
        site = max(0, discharge - export)
        grid = min(charge, bands['homeKwh'])
        cheap = min(grid, bands['homeLowKwh'])
        standard = grid - cheap
        row.update(chargeKwh=charge, dischargeKwh=discharge, siteKwh=site,
                   gridChargeKwh=grid, supplierEvKwh=bands['evKwh'],
                   supplierHomeGbp=bands['homeGbp'], supplierEvGbp=bands['evGbp'])
        low, peak = rates.get((key, 'Low')), rates.get((key, 'Standard'))
        if ((cheap and (low is None or not math.isfinite(low))) or
                ((site or standard) and (peak is None or not math.isfinite(peak)))):
            row['reason'] = 'missing_dated_home_rate'
            continue
        cost = (cheap * low if cheap else 0) + (standard * peak if standard else 0)
        benefit = site * peak if site else 0
        row.update(chargeCostGbp=cost, assumedHouseBenefitGbp=benefit,
                   scenarioGbp=benefit - cost)
    priced = [r for r in rows if r['scenarioGbp'] is not None]
    return dict(days=rows, pricedDays=len(priced), expectedDays=len(rows),
                pricedSubtotalGbp=sum(r['scenarioGbp'] for r in priced) if priced else None,
                assumptions='London calendar days before Fox sample coverage. Assume grid charging up to supplier Home import, Low first then Standard. Allocate measured Octopus export to battery first. Value remaining discharge at Standard. EV discharge cannot be separated. Excludes export earnings and credits. Never included in recorded recovery.')


def charging_audit(start, end, estimates, imports, discharge, evidence):
    """Replay a full-slot discharge pause. No SOC carry-forward or cash credit."""
    active, smart, maximum = evidence
    rows = []
    overnight = []
    rejected = 0
    for t in range(start, end, 1800):
        night = regular_cheap(t)
        est, meter = estimates.get(t), imports.get(t)
        if est is not None and (not meter or any(
                r.get('start') != t*1000 or r.get('end') != (t+1800)*1000
                for r in (est, meter)) or reconciled_import(meter, est) is None):
            rejected += int(not night)
            est = None
        low, standard, home = (est[k] if est else None for k in
                               ('evLowKwh', 'evStandardKwh', 'homeLowKwh'))
        observed = t in smart and t not in maximum
        if not (low or standard or home or observed or t in active):
            continue
        band = 'unknown'
        if home:
            band = 'mixed' if est['homeStandardKwh'] else 'low'
        elif est and est['homeStandardKwh']:
            band = 'standard'
        # Preserve the original daytime rule for a like-for-like comparison.
        previous = (not night and t not in maximum and not standard and
                    ((band == 'low' and (low or t in active or observed)) or
                     (band == 'unknown' and observed)))
        # Mode selection and a cheap Home band alone do not imply charging.
        pause = bool(low or standard or t in active or observed)
        if night and not pause:
            continue
        target = overnight if night else rows
        sample = discharge.get(t)
        target.append(dict(start=t*1000, homeBand=band, homeLowKwh=home,
                         evLowKwh=low, evStandardKwh=standard,
                         evStandardGbp=est.get('evStandardGbp') if est else None,
                         ohmeSmart=observed, maxMode=t in maximum,
                         dischargeKwh=sample[0] if covered(sample) else None,
                         previousPause=bool(previous), simulatePause=pause,
                         simulatedBatteryExportKwh=0 if pause else None,
                         simulatedDischargeKwh=0 if pause else None,
                         reviewHomeCharging=pause and band == 'low'))
    candidates = [r for r in rows if r['simulatePause']]
    known = [r['dischargeKwh'] for r in candidates if r['dischargeKwh'] is not None]
    extra = [r for r in candidates if not r['previousPause']]
    def subtotal(group):
        values = [r['dischargeKwh'] for r in group if r['dischargeKwh'] is not None]
        return sum(values) if values else None

    return dict(outsideOvernight=rows,
                additionalPauseIntervals=len(extra),
                additionalCoveredDischargeKwh=subtotal(extra),
                overnightPauseIntervals=len(overnight),
                overnightCoveredIntervals=sum(r['dischargeKwh'] is not None for r in overnight),
                overnightCoveredDischargeKwh=subtotal(overnight), rejectedSupplierIntervals=rejected,
                homeLowIntervals=sum(bool(r['homeLowKwh']) for r in rows),
                evLowIntervals=sum(bool(r['evLowKwh']) for r in rows),
                evLowWithoutHomeLowIntervals=sum(bool(r['evLowKwh']) and not r['homeLowKwh'] for r in rows),
                evStandardKwh=sum(r['evStandardKwh'] or 0 for r in rows),
                pauseIntervals=len(candidates), coveredPauseIntervals=len(known),
                coveredPauseDischargeKwh=sum(known) if known else None)


def report(db, history, now, ohme_evidence=None):
    audit = None
    scenario = None
    today = finance.london_date(now)
    last = today
    if finance.boundary(last)>now:
        last -= timedelta(days=1)
    first = finance.INSTALLATION
    days = []
    rewards={}
    for pending,key in ((False,'billCredits'),(True,'pendingBillCredits')):
        for item in history.get(key,[]):
            if item.get('kind') in ('charge-pack','octopoints','weekend-happy-hour') and math.isfinite(item['gbp']):
                rewards.setdefault(item['day'],[]).append((item['kind'],item['gbp'],pending))
    if today >= first:
        start = finance.boundary(first-timedelta(days=1))
        end = max(start,finance.boundary(last))
        windows = {}
        for metric in ('charge','discharge','pv','load','meter2'):
            points = db.execute('SELECT time,value FROM foxcloud_samples WHERE metric=? AND time>=? AND time<? ORDER BY time',
                                (metric,start-450,end+450)).fetchall()
            _, _, windows[metric] = integrate(points,start,end,slots=True)
        ev_slots,smart_slots,max_slots=observed_charging_slots(db) if ohme_evidence is None else ohme_evidence
        estimates = finance.index(history.get('supplierEstimates',[]))
        rates = rate_weights(estimates)
        first_sample = db.execute(
            "SELECT MIN(time) FROM foxcloud_samples WHERE metric IN ('charge','discharge')"
        ).fetchone()[0]
        scenario = early_daily_scenario(history, first_sample, today, rates)
        incoming = finance.index(history['streams']['gridImport'])
        outgoing = finance.index(history['streams']['gridExport'])
        prices = finance.index(history['tariffs']['export'])
        audit = charging_audit(start, end, estimates, incoming, windows['discharge'],
                               (ev_slots, smart_slots, max_slots))
        day = first
        while day<=last or (day==today and day.isoformat() in rewards):
            credit_only=day>last
            lo, hi = finance.boundary(day-timedelta(days=1)), finance.boundary(day)
            rows = []
            export_values=[]
            unpriced_export = 0.0
            mismatches = 0
            fox_count=import_count=export_count=estimate_count=0
            for t in range(lo,hi if not credit_only else lo,1800):
                out,price=outgoing.get(t),prices.get(t)
                incoming_row,estimate=incoming.get(t),estimates.get(t)
                end_ms=(t+1800)*1000
                fox_count+=covered(windows['charge'].get(t)) and covered(windows['discharge'].get(t))
                import_count+=bool(incoming_row and incoming_row['end']==end_ms)
                export_count+=bool(out and out['end']==end_ms)
                estimate_count+=bool(estimate and estimate['end']==end_ms)
                if (incoming_row and estimate and incoming_row['end'] == estimate['end'] == end_ms
                        and reconciled_import(incoming_row, estimate) is None):
                    mismatches += 1
                export_rate = export_rate_gbp(t, out, price)
                if export_rate is not None:
                    export_values.append(out['value'] * export_rate)
                elif (out and out['end'] == end_ms and out['value'] is not None
                      and math.isfinite(out['value']) and out['value'] > 0):
                    unpriced_export += out['value']
                # Third-party AC solar: signed negative meter 2 is a candidate,
                # not a validated PV reading. Per-slot balance gates credit.
                m=windows['meter2'].get(t)
                solar=windows['pv'].get(t)
                if m is not None and m[0]<=0 and m[1]>=1800*MIN_COVERAGE:
                    solar=[-m[0],m[1]]
                result = slot_value(t,windows['charge'].get(t),windows['discharge'].get(t),solar,windows['load'].get(t),
                                    incoming.get(t),out,price,estimates.get(t),rates,t in ev_slots,t in smart_slots,t in max_slots)
                if result is not None:
                    rows.append(result)
            expected = 0 if credit_only else (hi-lo)//1800
            solar_known = sum(r['solarKnown'] for r in rows)
            reward_lines=rewards.get(day.isoformat(),[])
            issued_lines=[(kind,value) for kind,value,unissued in reward_lines if not unissued]
            pending_lines=[(kind,value) for kind,value,unissued in reward_lines if unissued]
            reward=sum(value for _,value in issued_lines)
            pack=sum(value for kind,value in issued_lines if kind=='charge-pack')
            happy=sum(value for kind,value in issued_lines if kind=='weekend-happy-hour')
            points=sum(value for kind,value in issued_lines if kind=='octopoints')
            pending_pack=sum(value for kind,value in pending_lines if kind=='charge-pack')
            pending_points=sum(value for kind,value in pending_lines if kind=='octopoints')
            available=bool(rows or export_values or issued_lines)
            totals={k:sum(r[k] for r in rows) if available else None for k in FIELDS}
            if available:
                totals['exportGbp']=sum(export_values)
                totals['recoveryGbp']=totals['batteryHouseGrossGbp']+totals['exportGbp']-totals['gridChargeCostGbp']+reward
            uncertain=sum(r['rateUncertain'] for r in rows)
            missing=sum(r['rateMissing'] for r in rows)
            days.append(dict(day=day.isoformat(),expectedIntervals=expected,matchedIntervals=len(rows),
                             importMismatchIntervals=mismatches,
                             unpricedExportKwh=unpriced_export,
                             exportIntervals=len(export_values),foxIntervals=fox_count,meterImportIntervals=import_count,
                             meterExportIntervals=export_count,supplierIntervals=estimate_count,
                             rewardCount=len(issued_lines),chargePackRewardGbp=pack,weekendHappyHourCreditGbp=happy,octopointsCreditGbp=points,
                             pendingCreditCount=len(pending_lines),pendingChargePackGbp=pending_pack,
                             pendingOctopointsGbp=pending_points,pendingCreditGbp=sum(value for _,value in pending_lines),
                             creditOnly=credit_only,uncertainRateIntervals=uncertain,missingRateIntervals=missing,
                             solarKnownIntervals=solar_known,evBilledIntervals=sum(r['evBilled'] for r in rows),
                             evObservedIntervals=sum(r['evObserved'] for r in rows),
                             regularCheapIntervals=sum(r['regularCheap'] for r in rows),
                             smartCheapIntervals=sum(r['smartCheap'] for r in rows),
                             peakTariffIntervals=sum(r['peakTariff'] for r in rows),
                             maxChargeIntervals=sum(r['maxObserved'] for r in rows),
                             complete=not credit_only and len(rows)==expected and len(export_values)==expected and uncertain==0,
                             **totals))
            day += timedelta(days=1)
    months = sorted({d['day'][:7] for d in days},reverse=True)
    attempts={}
    if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='foxcloud_repair_attempts'").fetchone():
        attempts=dict(db.execute('SELECT day,attempted FROM foxcloud_repair_attempts ORDER BY attempted DESC LIMIT 12'))
    return dict(foxRepairAttempts=attempts,quality=QUALITY, installation=first.isoformat(), targetGbp=TARGET,
                chargingAudit=audit, earlyDailyScenario=scenario, assumptions=ASSUMPTIONS, days=days,
                months=[dict(month=m,**aggregate([d for d in days if d['day'].startswith(m)])) for m in months],
                lifetime=aggregate(days), forecast=None, verifiedEvExclusion=False)
