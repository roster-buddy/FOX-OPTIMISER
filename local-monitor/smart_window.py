"""Read-only, sampled Ohme evidence. Never establishes a supplier tariff."""
import json
import math
from datetime import datetime

LIMIT = 6 * 3600
MAX_AGE = 180
MAX_GAP = 150
SMART = {"smart", "smart_charge", "smart_charging", "dynamic", "dynamic_charge", "dynamic_charging"}
MAX = {"max", "max_charge", "max_charging"}


def timestamp(reading):
    try:
        dt = datetime.fromisoformat(reading.get("last_reported") or reading.get("last_updated"))
        if dt.tzinfo is None:
            return None
        t = dt.timestamp()
        return t if math.isfinite(t) else None
    except (ValueError, TypeError, AttributeError, OverflowError):
        return None


def classify(payload, stamp):
    if not isinstance(payload, dict) or payload.get("connected") is not True:
        return "unknown", None
    readings = payload.get("readings")
    if not isinstance(readings, dict):
        return "unknown", None
    status, power, mode = (readings.get(k, {}) for k in ("ev_status", "ev_power", "ev_charge_mode"))
    if not all(isinstance(r, dict) for r in (status, power, mode)):
        return "unknown", None
    def available(r):
        t = timestamp(r)
        return r.get("status") == "available" and t is not None and t <= stamp + 1
    if not all(available(r) and stamp - timestamp(r) <= MAX_AGE for r in (status, power)):
        return "unknown", None
    state = str(status.get("value", "")).lower().strip()
    kw = power.get("value")
    unit = str(power.get("unit", "")).lower()
    if type(kw) not in (int, float) or not math.isfinite(kw) or kw < 0 or unit not in ("w", "kw"):
        return "unknown", None
    if unit == "w":
        kw /= 1000
    if state in ("plugged_in", "unplugged", "plugged", "idle", "paused", "finished") and kw <= .05:
        return "idle", None
    if state != "charging" or kw <= .05 or not available(mode):
        return "unknown", None
    m = str(mode.get("value", "")).lower().strip().replace("-", "_").replace(" ", "_")
    # A selected mode is persistent; unlike power it need not change every minute.
    return ("smart" if m in SMART else "max" if m in MAX else "unknown",
            min(timestamp(status), timestamp(power)))


def report(db, now):
    start = int(now // 1800) * 1800
    cutoff = now - 86400
    smart = maximum = known = 0.0
    observed_smart = observed_max = False
    prev = None
    for stamp, raw in db.execute(
        "SELECT time,payload FROM snapshots WHERE time>=? AND time<=? ORDER BY time",
        (cutoff - MAX_GAP, now),
    ):
        try:
            state, evidence_at = classify(json.loads(raw), stamp)
        except (ValueError, TypeError):
            state, evidence_at = "unknown", None
        if stamp >= start and evidence_at is not None and evidence_at >= start:
            observed_smart |= state == "smart"
            observed_max |= state == "max"
        # Only consecutive, corroborating samples accrue duration. Do not
        # round a short charge to 30 minutes or fill telemetry gaps.
        if prev and 0 < stamp - prev[0] <= MAX_GAP and state == prev[1] and state != "unknown":
            elapsed = max(0.0, stamp - max(cutoff, prev[0]))
            known += elapsed
            if state == "smart":
                smart += elapsed
            elif state == "max":
                maximum += elapsed
        prev = (stamp, state)
    return {
        "start": start, "end": start + 1800,
        "observedSmart": observed_smart, "observedMax": observed_max,
        "candidate": observed_smart and not observed_max and smart < LIMIT,
        "smartSeconds": round(smart), "maxSeconds": round(maximum),
        "unclassifiedSeconds": round(max(0, 86400 - known)),
        "limitSeconds": LIMIT, "supplierVerified": False,
    }
