"""Conditional historical battery demonstration, not a verified savings ledger.

Only local reads. Reuse timestamped samples and supplier interval costs. No
inverter/PV/EV source classification is asserted by this counterfactual.
"""
from collections import defaultdict
from datetime import date, timedelta
import math

import financial_adapter as finance
from foxcloud_samples import integrate, uk_offset
from tariff_policy import avoidance_rate, observed_charging_slots, regular_cheap

MIN_COVERAGE = 0.95
FIELDS = ('chargeKwh', 'dischargeKwh', 'gridChargeKwh', 'otherChargeKwh',
          'attributedExportKwh', 'assumedHouseKwh', 'evExcludedKwh',
          'gridChargeCostGbp', 'solarOpportunityGbp', 'houseAvoidedGbp',
          'attributedExportGbp', 'exportUpliftGbp', 'netGbp', 'netWithoutHouseGbp')
ASSUMPTIONS = (
    'FoxCloud estimated charge/discharge treated as AC-equivalent; electrical measurement boundaries are unverified.',
    'Charging up to reconciled Home import excluding EV-billed energy is valued at the Home rate; remaining charge is assumed otherwise exportable at the contemporaneous export rate.',
    'Discharge up to metered export is allocated to battery export first; remaining discharge is assumed to offset site imports. Concurrent solar export cannot be separated.',
    'No household avoided-import benefit is counted in intervals with supplier EV-billed energy or observed Ohme charging. Other intervals assume remaining discharge serves the house; physical EV exclusion is not verified.',
    'Household avoided cost uses low rates only 23:30–05:30 or a dated active Ohme Smart charging half-hour; otherwise use the dated standard rate. Actual charging cost uses the observed weighted Home rate.',
    'Costs are charged when energy enters storage and benefits when discharged; no opening/closing inventory valuation, wear, export feasibility or forced-export counterfactual is established.',
    'Only matched intervals are totalled, including negative results; gaps can omit costs or benefits. Charge Pack rewards and standing charges stay in the separate actual bill ledger.',
)


def rate_weights(estimates):
    """Observed rate for each civil date/category, weighted by billed energy."""
    totals = defaultdict(lambda: [0.0, 0.0])
    for t, row in estimates.items():
        day = finance.london_date(t).isoformat()
        for band in ('Low', 'Standard'):
            energy = row['home'+band+'Kwh']
            if energy > 0:
                pair = totals[day, band]
                pair[0] += row['home'+band+'Gbp']
                pair[1] += energy
    return {key: cost/kwh for key, (cost, kwh) in totals.items() if kwh > 0}


def home_rate(slot, estimate, rates):
    energy = estimate['homeLowKwh'] + estimate['homeStandardKwh']
    if energy > 0:
        return (estimate['homeLowGbp'] + estimate['homeStandardGbp'])/energy, 'observed_home'
    # A conditional tariff assumption, not a historical tariff confirmation.
    local_seconds = (slot + uk_offset(slot)) % 86400
    band = 'Low' if local_seconds >= 23*3600+1800 or local_seconds < 5*3600+1800 else 'Standard'
    value = rates.get((finance.london_date(slot).isoformat(), band))
    return value, 'assumed_clock_band'


def reconciled_import(incoming, estimate):
    """Return Home and EV kWh only where all bands agree with the meter."""
    bands = [estimate.get(k) for k in ('homeLowKwh', 'homeStandardKwh', 'evLowKwh', 'evStandardKwh')]
    meter = incoming.get('value')
    if any(type(v) not in (int, float) or not math.isfinite(v) or v < 0 for v in [meter, *bands]):
        return None
    home, ev = sum(bands[:2]), sum(bands[2:])
    if abs(home + ev - meter) > .00001:
        return None
    return home, ev


def slot_value(slot, c, d, incoming, outgoing, price, estimate, rates, ev_observed=False, smart_observed=False):
    """One matched interval, with explicit allocation and no double-counted cash."""
    if any(x is None for x in (c, d, incoming, outgoing, price, estimate)):
        return None, 'missing'
    if min(c[1], d[1]) < 1800*MIN_COVERAGE:
        return None, 'sample_gap'
    end = (slot+1800)*1000
    if any(row['end'] != end for row in (incoming, outgoing, price, estimate)):
        return None, 'missing'
    charge, discharge = c[0], d[0]
    split = reconciled_import(incoming, estimate)
    if split is None:
        return None, 'import_mismatch'
    home_import, ev_import = split
    grid_charge = min(charge, home_import)
    other_charge = charge-grid_charge
    exported = min(discharge, outgoing['value'])
    site = discharge-exported
    ev_billed = ev_import > 0
    house = 0.0 if ev_billed or ev_observed or smart_observed else site
    cost_rate, source = home_rate(slot, estimate, rates)
    rate, confirmed = avoidance_rate(slot, estimate, rates, smart_observed)
    export_rate = price['pence']/100
    if (grid_charge > 0 and (cost_rate is None or not math.isfinite(cost_rate))) or (house > 0 and (rate is None or not math.isfinite(rate))):
        return None, 'home_rate_missing'
    if not math.isfinite(export_rate):
        return None, 'missing'
    purchase = grid_charge*cost_rate if grid_charge else 0.0
    avoided = house*rate if house else 0.0
    opportunity = other_charge*export_rate
    revenue = exported*export_rate
    export_only_net = revenue-purchase-opportunity
    return dict(chargeKwh=charge, dischargeKwh=discharge, gridChargeKwh=grid_charge,
                otherChargeKwh=other_charge, attributedExportKwh=exported,
                assumedHouseKwh=house, evExcludedKwh=site-house,
                gridChargeCostGbp=purchase, solarOpportunityGbp=opportunity,
                houseAvoidedGbp=avoided, attributedExportGbp=revenue,
                exportUpliftGbp=exported*(export_rate-finance.BASELINE_GBP),
                netGbp=export_only_net+avoided, netWithoutHouseGbp=export_only_net,
                assumedRate=(source=='assumed_clock_band' and grid_charge>0) or (house>0 and (not confirmed or estimate['homeLowKwh' if regular_cheap(slot) or smart_observed else 'homeStandardKwh']==0))), None


def aggregate(days):
    used = [d for d in days if d['matchedIntervals']]
    return dict(days=len(days), matchedDays=len(used),
                completeDays=sum(d['matchedIntervals']==d['expectedIntervals'] for d in used),
                expectedIntervals=sum(d['expectedIntervals'] for d in days),
                matchedIntervals=sum(d['matchedIntervals'] for d in days),
                assumedRateIntervals=sum(d['assumedRateIntervals'] for d in days),
                importMismatchIntervals=sum(d["importMismatchIntervals"] for d in days),
                missingIntervals=sum(d['missingIntervals'] for d in days),
                sampleGapIntervals=sum(d['sampleGapIntervals'] for d in days),
                missingHomeRateIntervals=sum(d['missingHomeRateIntervals'] for d in days),
                **{key: sum(d[key] for d in used) if used else None for key in FIELDS})


def report(db, history, ohme_evidence=None):
    # Read raw retained samples, not a second API call. Integrate across adjacent
    # dates so a normal midnight sample boundary does not create artificial gaps.
    sample_days = history.get('foxcloudSampleDays', [])
    days = []
    if sample_days:
        first = date.fromisoformat(sample_days[0]['day'])
        last = date.fromisoformat(sample_days[-1]['day'])
        start, end = finance.civil_start(first), finance.civil_start(last+timedelta(days=1))
        windows = {}
        for metric in ('charge', 'discharge'):
            points = db.execute('SELECT time,value FROM foxcloud_samples WHERE metric=? AND time>=? AND time<? ORDER BY time',
                                (metric,start-450,end+450)).fetchall()
            _, _, windows[metric] = integrate(points,start,end,slots=True)
        estimates = finance.index(history.get('supplierEstimates', []))
        rates = rate_weights(estimates)
        ev_slots,smart_slots,_=observed_charging_slots(db) if ohme_evidence is None else ohme_evidence
        incoming = finance.index(history['streams']['gridImport'])
        outgoing = finance.index(history['streams']['gridExport'])
        prices = finance.index(history['tariffs']['export'])
        day = first
        while day <= last:
            lo, hi = finance.civil_start(day), finance.civil_start(day+timedelta(days=1))
            values = []
            rejected = defaultdict(int)
            for slot in range(lo, hi, 1800):
                result, reason = slot_value(slot, windows['charge'].get(slot), windows['discharge'].get(slot),
                                            incoming.get(slot), outgoing.get(slot), prices.get(slot),
                                            estimates.get(slot), rates, slot in ev_slots, slot in smart_slots)
                if result is None:
                    rejected[reason] += 1
                else:
                    values.append(result)
            days.append(dict(day=day.isoformat(), expectedIntervals=(hi-lo)//1800,
                             matchedIntervals=len(values), assumedRateIntervals=sum(v['assumedRate'] for v in values),
                             importMismatchIntervals=rejected['import_mismatch'],
                             missingIntervals=rejected['missing'], sampleGapIntervals=rejected['sample_gap'],
                             missingHomeRateIntervals=rejected['home_rate_missing'],
                             **{key: sum(v[key] for v in values) if values else None for key in FIELDS}))
            day += timedelta(days=1)
    months = sorted({d['day'][:7] for d in days}, reverse=True)
    return dict(quality='conditional_historical_demonstration', assumptions=ASSUMPTIONS,
                days=days, months=[dict(month=m, **aggregate([d for d in days if d['day'].startswith(m)])) for m in months],
                lifetime=aggregate(days), verifiedSavingsGbp=None, verifiedForcedExportProfitGbp=None,
                verifiedEvExclusion=False, forecast=None, targetGbp=4800,
                forecastReason='No forecast from this conditional partial-interval demonstration. Verified battery recovery requires validated energy boundaries, EV allocation and incremental export benefit.')
