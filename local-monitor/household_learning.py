"""Descriptive household load history, not a forecast or dispatch plan."""
from collections import Counter
from datetime import date, datetime, timedelta
import json
import math
from statistics import median, mean

import financial_adapter as finance
from foxcloud_samples import integrate, MAX_GAP
from investment_recovery import covered
from tariff_policy import observed_charging_slots

WINDOW_DAYS = 42
HISTORY_DAYS = 365
LEARNING_WINDOWS = (7, 42, 90, 365)
HOLDOUT_DAYS = 7
MIN_SAMPLES = {'weekday': 5, 'weekend': 3}
OHME_GAP = 180
METRICS = ('load', 'charge', 'discharge', 'meter2')


def aligned(row, slot):
    return row is not None and row.get('start') == slot*1000 and row.get('end') == (slot+1800)*1000


def nonnegative(*values):
    return all(type(v) in (int, float) and math.isfinite(v) and v >= 0 for v in values)


def household_sample(slot, windows, incoming, outgoing, estimate, ev_active):
    """Return a candidate load or a reason for excluding this half-hour.

    Octopus categories describe grid billing, not the physical EV energy path.
    Zero EV-billed import is useful historical evidence but not proof of no EV.
    """
    if ev_active:
        return None, 'evObserved'
    if not all(aligned(r, slot) for r in (incoming, outgoing, estimate)):
        return None, 'missingMeterOrSupplier'
    imp, exp = incoming.get('value'), outgoing.get('value')
    categories = [estimate.get(k) for k in ('homeLowKwh','homeStandardKwh','evLowKwh','evStandardKwh')]
    if not nonnegative(imp, exp, *categories) or abs(sum(categories)-imp) > .00001:
        return None, 'unreconciledSupplier'
    if categories[2] + categories[3] > 0:
        return None, 'evBilled'
    load, charge, discharge, external = (windows[k].get(slot) for k in METRICS)
    if not all(covered(v) for v in (load, charge, discharge)):
        return None, 'missingFox'
    # This installation has third-party AC solar. Do not substitute the
    # unsupported native PV zero for missing external meter data.
    if external is None or not covered([-external[0], external[1]]):
        return None, 'unknownSolar'
    l, c, d, p = load[0], charge[0], discharge[0], -external[0]
    supply, demand = p+d+imp, l+c+exp
    if abs(supply-demand) > max(.05, .10*max(supply,demand)):
        return None, 'unbalancedEnergy'
    return l, None


def fresh(reading, t):
    try:
        stamp = reading.get('last_reported') or reading.get('last_updated')
        dt = datetime.fromisoformat(stamp.replace('Z','+00:00'))
        return dt.tzinfo is not None and 0 <= t-dt.timestamp() <= 1200
    except (TypeError, ValueError, OverflowError, AttributeError):
        return False


def unplugged_evidence(db, start, end, diagnostics=None):
    """Corroborate no EV with sustained fresh unplugged/zero-power snapshots.

    Missing/stale snapshots do not count as absence. Never convert a gap
    between isolated unplugged observations into a confirmed whole interval.
    """
    groups = {}
    for t, payload in db.execute('SELECT time,payload FROM snapshots WHERE time>=? AND time<? ORDER BY time', (start,end)):
        reason = 'missingOhmeState'
        try:
            data = json.loads(payload)
            r = data['readings']
            power, status = r.get('ev_power', {}), r.get('ev_status', {})
            scale = {'w': .001, 'kw': 1}.get(str(power.get('unit')).lower())
            value = power.get('value')
            if data.get('connected') and status.get('value') is not None and scale is not None and nonnegative(value):
                if not fresh(status,t) or not fresh(power,t):
                    reason = 'staleOhmeState'
                elif status.get('value') != 'unplugged' or value*scale > .05:
                    reason = 'notUnplugged'
                else:
                    reason = None
        except (KeyError, TypeError, ValueError, AttributeError):
            pass
        groups.setdefault(int(t//1800)*1800, []).append((t, reason))
    result = set()
    for slot, observations in groups.items():
        failed = {reason for _,reason in observations if reason}
        if failed:
            # One reason per slot; never infer absence from stale data.
            if diagnostics is not None:
                diagnostics[slot] = next(k for k in ('notUnplugged','staleOhmeState','missingOhmeState') if k in failed)
            continue
        times = [t for t,_ in observations]
        if all(b-a <= OHME_GAP for a,b in zip([slot]+times, times+[slot+1800])):
            result.add(slot)
        elif diagnostics is not None:
            diagnostics[slot] = 'snapshotGap'
    return result


def validation(observations, first, today, absences=frozenset()):
    """Hold out the last seven completed civil days; never train on them.

    All comparisons use exactly the same eligible observed slots. A flat
    weekday/weekend median is the naive benchmark. No missing energy is filled.
    """
    cutoff = max(first, today-timedelta(days=HOLDOUT_DAYS))
    training = {kind: [[] for _ in range(48)] for kind in MIN_SAMPLES}
    holdout = []
    for day,kind,i,value,checked in observations:
        if day in absences:
            continue
        if day < cutoff:
            training[kind][i].append(value)
        else:
            holdout.append((day,kind,i,value,checked))
    naive = {kind: median([v for slot in bins for v in slot]) if any(bins) else None
             for kind,bins in training.items()}
    shaped = {kind: [median(slot) if len(slot)>=MIN_SAMPLES[kind] else None for slot in bins]
              for kind,bins in training.items()}
    comparisons = []
    for day,kind,i,value,checked in holdout:
        prediction = shaped[kind][i]
        if prediction is not None and naive[kind] is not None:
            comparisons.append((day,kind,value,prediction,naive[kind],checked))

    def metrics(items):
        n = len(items)
        if not n:
            return dict(comparedIntervals=0, ohmeCorroborated=0, actualKwh=None,
                        profileKwh=None, maeKwh=None, baselineMaeKwh=None, biasKwh=None,
                        absoluteErrorPercent=None)
        actual = sum(r[2] for r in items)
        predicted = sum(r[3] for r in items)
        error = sum(abs(r[3]-r[2]) for r in items)
        return dict(comparedIntervals=n,ohmeCorroborated=sum(r[5] for r in items),
                    actualKwh=actual,profileKwh=predicted,maeKwh=error/n,
                    baselineMaeKwh=mean(abs(r[4]-r[2]) for r in items),
                    biasKwh=(predicted-actual)/n,
                    absoluteErrorPercent=100*error/actual if actual>0 else None)

    days = []
    day = cutoff
    while day < today:
        if day in absences:
            day += timedelta(days=1)
            continue
        daily = metrics([r for r in comparisons if r[0]==day])
        expected = (finance.civil_start(day+timedelta(days=1))-finance.civil_start(day))//1800
        days.append(dict(day=day.isoformat(),expectedIntervals=expected,
                         eligibleIntervals=sum(r[0]==day for r in holdout),
                         complete=daily['comparedIntervals']==expected,**daily))
        day += timedelta(days=1)
    return dict(quality='historical_replay_only', trainFrom=first.isoformat(),
                trainThrough=(cutoff-timedelta(days=1)).isoformat() if cutoff>first else None,
                testFrom=cutoff.isoformat(), testThrough=(today-timedelta(days=1)).isoformat(),
                trainingDays=(cutoff-first).days-sum(first<=d<cutoff for d in absences),
                trainingIntervals=sum(len(slot) for bins in training.values() for slot in bins),
                expectedIntervals=sum(d['expectedIntervals'] for d in days),
                eligibleIntervals=len(holdout),
                completeDays=sum(d['complete'] for d in days),
                byKind={kind:dict(eligibleIntervals=sum(r[1]==kind for r in holdout),
                                 **metrics([r for r in comparisons if r[1]==kind]))
                        for kind in MIN_SAMPLES},
                excludedHolidayDays=sum(cutoff<=d<today for d in absences),
                days=days, **metrics(comparisons))


def load_absences(path):
    """Local administrative file only; absence dates never go to external APIs."""
    try:
        ranges = json.loads(path.read_text())
        if not isinstance(ranges, list):
            raise ValueError("Household absences must be a list")
        return ranges
    except FileNotFoundError:
        return []


def absence_dates(ranges, first, today):
    """Validate local confirmed day ranges; inclusive UK calendar dates."""
    result = set()
    if not isinstance(ranges, list):
        raise ValueError('Household absences must be a list of date ranges')
    for item in ranges:
        if not isinstance(item, dict) or set(item) != {'from', 'through'}:
            raise ValueError('Absence ranges require from and through dates')
        lo, hi = (date.fromisoformat(item[k]) for k in ('from','through'))
        if hi < lo:
            raise ValueError('Absence end precedes start')
        day = max(first,lo)
        while day <= min(hi,today-timedelta(days=1)):
            result.add(day)
            day += timedelta(days=1)
    return result


def learning_start(first, today, days, absences):
    """Look back across confirmed absences without replacing missing data."""
    day = today
    normal = 0
    while day > first and normal < days:
        day -= timedelta(days=1)
        if day not in absences:
            normal += 1
    return day


def describe_profile(observations, first, today, absences):
    bins = {kind: [[] for _ in range(48)] for kind in MIN_SAMPLES}
    usable_days, matched_days = set(), set()
    for day,kind,i,value,checked in observations:
        if not first<=day<today or day in absences:
            continue
        bins[kind][i].append((value,checked))
        usable_days.add(day)
        if checked:
            matched_days.add(day)

    def describe(items, minimum):
        return dict(samples=len(items), ohmeCorroborated=sum(checked for _,checked in items),
                    medianKwh=median(v for v,_ in items) if len(items)>=minimum else None)

    profile = {kind: [dict(time=f'{i//2:02d}:{30*(i%2):02d}', **describe(items,MIN_SAMPLES[kind]))
                      for i,items in enumerate(series)] for kind,series in bins.items()}
    return dict(fromDay=first.isoformat(),throughDay=(today-timedelta(days=1)).isoformat(),
                eligibleIntervals=sum(len(slot) for bins_for_kind in bins.values() for slot in bins_for_kind),
                eligibleDays=len(usable_days),ohmeCorroboratedDays=len(matched_days),
                excludedHolidayDays=sum(first<=d<today for d in absences),
                profiles=profile,readySlots={kind:sum(r['medianKwh'] is not None for r in rows)
                                             for kind,rows in profile.items()})


def possible_absences(observations, first, today, confirmed):
    """Flag sustained low load, not proof of occupancy. No automatic exclusion.

    Compare at least 36 similar-clock eligible slots to a prior 90-day profile
    with at least 14 usable dates. Freeze the baseline during a low run.
    """
    by_day = {}
    for day,kind,i,value,checked in observations:
        if day not in confirmed:
            by_day.setdefault(day,{})[i] = value
    result, run = [], []
    reference = None

    def finish():
        if len(run)>=3:
            result.append(dict(fromDay=run[0][0].isoformat(),throughDay=run[-1][0].isoformat(),
                               days=len(run),meanComparedRatio=round(mean(r for _,r in run),3)))

    day = first
    while day < today:
        values = by_day.get(day,{})
        if len(values)>=36:
            if not run:
                previous = [(d,slots) for d,slots in by_day.items()
                            if day-timedelta(days=90)<=d<day and len(slots)>=36]
                if len(previous)>=14:
                    reference = {}
                    for kind in MIN_SAMPLES:
                        for i in range(48):
                            samples = [slots[i] for d,slots in previous if
                                       ('weekday' if d.weekday()<5 else 'weekend')==kind and i in slots]
                            if len(samples)>=MIN_SAMPLES[kind]:
                                reference[kind,i] = median(samples)
                else:
                    reference = None
            kind = 'weekday' if day.weekday()<5 else 'weekend'
            pairs = [(v,reference[kind,i]) for i,v in values.items()
                     if reference is not None and (kind,i) in reference]
            baseline = sum(b for _,b in pairs)
            if len(pairs)>=36 and baseline>0:
                ratio = sum(v for v,_ in pairs)/baseline
                if ratio<.5:
                    run.append((day,ratio))
                    day += timedelta(days=1)
                    continue
        finish()
        run, reference = [], None
        day += timedelta(days=1)
    finish()
    return result


def zero_flow_slots(points, start, end):
    """Use in-slot readings so interpolation across a restart cannot hide a gap."""
    groups = {}
    for ts, value in points:
        if start <= ts < end:
            groups.setdefault(int(ts // 1800) * 1800, []).append((ts, value))
    return {slot for slot, samples in groups.items()
            if samples[-1][0] - samples[0][0] >= 1200
            and all(value == 0 for _, value in samples)
            and all(b[0] - a[0] <= MAX_GAP for a, b in zip(samples, samples[1:]))}


def meter_value(index, slot):
    reading = index.get(slot)
    if aligned(reading, slot) and nonnegative(reading.get('value')):
        return reading['value']
    return None


def report(db, history, now, ohme_evidence=None, confirmed_absences=None):
    today = finance.london_date(now)
    earliest = max(finance.INSTALLATION, today-timedelta(days=HISTORY_DAYS))
    ranges = [] if confirmed_absences is None else confirmed_absences
    absences = absence_dates(ranges,earliest,today)
    first = learning_start(earliest,today,WINDOW_DAYS,absences)
    start, end = finance.civil_start(earliest), finance.civil_start(today)
    windows = {}
    quiet = []
    for metric in METRICS:
        points = db.execute('SELECT time,value FROM foxcloud_samples WHERE metric=? AND time>=? AND time<? ORDER BY time',
                            (metric,start-MAX_GAP,end+MAX_GAP)).fetchall()
        # Reject invalid sample pairs rather than bridging across bad readings.
        points = [(t,v if type(v) in (int,float) and math.isfinite(v) else math.nan) for t,v in points]
        if metric in ('load', 'charge', 'discharge'):
            quiet.append(zero_flow_slots(points, start, end))
        _,_,windows[metric] = integrate(points,start,end,slots=True)
    estimates = finance.index(history.get('supplierEstimates',[]))
    incoming = finance.index(history['streams']['gridImport'])
    outgoing = finance.index(history['streams']['gridExport'])
    # Simultaneously flat Fox channels are suspicious even with Octopus pending.
    # Meter flows are evidence only. Neither direction represents household load.
    suspect = set.intersection(*quiet)
    outages = [dict(start=t*1000, octopusImportKwh=meter_value(incoming, t),
                    octopusExportKwh=meter_value(outgoing, t)) for t in sorted(suspect)]
    active, smart, _ = observed_charging_slots(db) if ohme_evidence is None else ohme_evidence
    ohme_diagnostics = {}
    corroborated = unplugged_evidence(db,start,end,ohme_diagnostics)
    ohme_unconfirmed = Counter()
    counts = Counter()
    observations = []
    day = earliest
    while day < today:
        lo,hi = finance.civil_start(day),finance.civil_start(day+timedelta(days=1))
        if day in absences:
            if day>=first:
                counts['confirmedHoliday'] += (hi-lo)//1800
            day += timedelta(days=1)
            continue
        if hi-lo != 86400:
            if day>=first:
                counts['clockChange'] += (hi-lo)//1800
            day += timedelta(days=1)
            continue
        kind = 'weekday' if day.weekday()<5 else 'weekend'
        for i,t in enumerate(range(lo,hi,1800)):
            if t in suspect:
                if day >= first:
                    counts['suspectedFoxOutage'] += 1
                continue
            value, reason = household_sample(t,windows,incoming.get(t),outgoing.get(t),estimates.get(t),t in active or t in smart)
            if reason:
                if day>=first:
                    counts[reason] += 1
                continue
            checked = t in corroborated
            observations.append((day,kind,i,value,checked))
            if day>=first:
                counts['ohmeCorroborated' if checked else 'supplierOnly'] += 1
                if not checked:
                    ohme_unconfirmed[ohme_diagnostics.get(t,'noSnapshots')] += 1
        day += timedelta(days=1)

    primary = describe_profile(observations,first,today,absences)
    learning_windows = {}
    for days in LEARNING_WINDOWS:
        lo = learning_start(earliest,today,days,absences)
        profile = describe_profile(observations,lo,today,absences)
        profile['targetDays'] = days
        profile['availableNormalDays'] = (today-lo).days-profile['excludedHolidayDays']
        profile['validation'] = validation([r for r in observations if r[0]>=lo],lo,today,absences) if days>=42 else None
        learning_windows[str(days)] = profile
    return dict(quality='historical_household_candidates', **primary, windowDays=WINDOW_DAYS,
                suspectedFoxOutages=outages,
                expectedIntervals=sum(counts.values()),counts=dict(counts),minimumSamples=MIN_SAMPLES,
                ohmeUnconfirmed=dict(ohme_unconfirmed),validation=learning_windows[str(WINDOW_DAYS)]['validation'],
                learningWindows=learning_windows,historyFrom=earliest.isoformat(),
                confirmedAbsences=ranges,possibleAbsences=possible_absences(observations,earliest,today,absences),
                forecast=None, verifiedEvExclusion=False)
