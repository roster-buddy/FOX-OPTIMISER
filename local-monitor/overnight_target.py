"""Energy-only simulation. No actuator, price optimisation or export dispatch."""
from datetime import datetime
from math import ceil, isfinite

from solar_report import UK

CAPACITY = 10.0
MINIMUM = .05 * CAPACITY
RESERVE = .20 * CAPACITY
EFFICIENCY = .95  # Assumed in each direction, not measured.


def simulate(intervals, solar_factor):
    """Work backwards from 23:30, enforcing the reserve at the start of 19:00."""
    flows = []
    for row in intervals:
        local = datetime.fromtimestamp(row['start'], UK)
        minute = 60*local.hour + local.minute
        if 330 <= minute < 1410:
            load, pv = row['loadKwh'], row['solarKwh']
            if any(v is None or not isfinite(v) or v < 0 for v in (load, pv)):
                return dict(status='missing energy')
            net = load - pv*solar_factor
            debit = net/EFFICIENCY if net >= 0 else net*EFFICIENCY
            flows.append((row['start'], minute, debit))
    if [m for _,m,_ in flows] != list(range(330,1410,30)):
        return dict(status='incomplete peak window')
    required = MINIMUM
    for _, minute, debit in reversed(flows):
        required = max(RESERVE if minute == 1140 else MINIMUM, required+debit)
        if required > CAPACITY+1e-9:
            return dict(status='capacity exceeded, grid support needed')
    target = ceil(required*100/CAPACITY-1e-9)
    energy = target*CAPACITY/100
    path = []
    for stamp, minute, debit in flows:
        path.append(dict(start=stamp, socPct=round(energy*100/CAPACITY,3)))
        if minute == 1140:
            reserve = energy
        energy = min(CAPACITY, energy-debit)
    return dict(status='modelled', target0530Pct=target, soc1900Pct=round(reserve*100/CAPACITY,2),
                soc2330Pct=round(energy*100/CAPACITY,2), trajectory=path)


def scenarios(demand, solar):
    if demand['status'] != 'complete':
        return {}
    base = solar['expected']
    if not isfinite(base) or base < 0:
        return {}
    return {name:simulate(demand['intervals'], solar[name]/base if base else 0)
            for name in ('low','expected','high') if isfinite(solar[name]) and solar[name]>=0}
