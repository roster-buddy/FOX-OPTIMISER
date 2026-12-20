"""Read-only dated household tariff policy for counterfactual battery savings."""
from datetime import datetime
import math
import json

import financial_adapter as finance
from foxcloud_samples import uk_offset


def regular_cheap(slot):
    seconds=(slot+uk_offset(slot))%86400
    return seconds>=23*3600+1800 or seconds<5*3600+1800


def avoidance_rate(slot, estimate, rates, smart=False):
    """Ben's tariff rule, independent of the actual weighted import cost."""
    cheap=regular_cheap(slot) or smart
    band='Low' if cheap else 'Standard'
    rate=rates.get((finance.london_date(slot).isoformat(),band))
    # A positive, observed quantity in the chosen band gives a dated price
    # when the caller has no separate daily weighted rate. Never substitute
    # the opposite band, even if that is what the supplier billed.
    energy=estimate['home'+band+'Kwh']
    if rate is None and energy>0:
        rate=estimate['home'+band+'Gbp']/energy
    confirmed=cheap or (estimate['homeStandardKwh']>0 and estimate['homeLowKwh']==0)
    return rate, confirmed


SMART_MODES={'dynamic','dynamic charge','dynamic charging','smart','smart charge','smart charging'}
MAX_MODES={'max','max charge','max charging'}


def observed_charging_slots(db):
    """Dated Ohme evidence only: fresh active charging plus an explicit mode.
    An undated schedule, positive power alone, or unknown mode is not Smart.
    Any observed Max mode overrides Smart for the same half-hour.
    """
    charging,smart,maximum=set(),set(),set()
    if not db.execute("SELECT name FROM sqlite_master WHERE type='table' AND name='snapshots'").fetchone():
        return charging,smart,maximum

    def fresh(r,t,same_slot=False):
        try:
            stamp=r.get('last_reported') or r.get('last_updated')
            dt=datetime.fromisoformat(stamp.replace('Z','+00:00'))
            return (dt.tzinfo is not None and 0<=t-dt.timestamp()<=1200
                    and (not same_slot or int(dt.timestamp()//1800)==int(t//1800)))
        except (TypeError,ValueError,OverflowError,AttributeError):
            return False

    for t,payload in db.execute('SELECT time,payload FROM snapshots'):
        try:
            data=json.loads(payload)
            if not data.get('connected'):
                continue
            readings=data['readings']
            slot=int(t//1800)*1800
            mode=readings.get('ev_charge_mode',{})
            mode_value=str(mode.get('value') or '').lower().replace('_',' ').replace('-',' ').strip() if fresh(mode,t) else ''
            value=readings.get('ev_power',{})
            active=False
            try:
                scale={'w':.001,'kw':1}.get(str(value.get('unit')).lower())
                v=float(value['value'])
                active=fresh(value,t,True) and scale is not None and math.isfinite(v) and v*scale>.05
            except (KeyError,TypeError,ValueError,OverflowError):
                pass
            status=readings.get('ev_status',{})
            active=active or (fresh(status,t,True) and str(status.get('value')).strip().lower()=='charging')
            if mode_value in MAX_MODES:
                maximum.add(slot)
            if active:
                charging.add(slot)
                if mode_value in SMART_MODES:
                    smart.add(slot)
        except (KeyError,TypeError,ValueError,OverflowError,AttributeError):
            continue
    return charging,smart-maximum,maximum


def observed_ev_slots(db):
    return observed_charging_slots(db)[0]


