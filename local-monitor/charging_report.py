"""Read-only HomeClaw diagnostic for simulated battery protection."""
import sqlite3
import time
from datetime import datetime
from zoneinfo import ZoneInfo

import accounting
import investment_recovery


def show(audit):
    print('Completed days | overnight fields cover 23:30–05:30, all others outside')
    for name, value in audit.items():
        if name != 'outsideOvernight':
            print(name, round(value, 4) if isinstance(value, float) else value)
    print('London time | Home band | EV low kWh | EV standard kWh | EV standard GBP | Fox discharge kWh | previous pause | new pause | review Home charging')
    for row in audit['outsideOvernight']:
        if row['evStandardKwh'] or row['simulatePause'] or row['dischargeKwh']:
            stamp = datetime.fromtimestamp(row['start']/1000, ZoneInfo('Europe/London'))
            values = [row[k] for k in ('evLowKwh','evStandardKwh','evStandardGbp','dischargeKwh')]
            print(stamp.isoformat(timespec='minutes'), row['homeBand'],
                  *('unknown' if v is None else round(v, 4) for v in values),
                  row['previousPause'], row['simulatePause'], row['reviewHomeCharging'], sep=' | ')
    print('Model pauses battery discharge and battery export for whole half-hours. Overlap is not EV energy or savings.')


if __name__ == '__main__':
    with sqlite3.connect('file:/data/readings.sqlite3?mode=ro', uri=True) as db:
        db.execute('BEGIN')
        audit = investment_recovery.report(db, accounting.read(db), time.time())['chargingAudit']
        if audit is not None:
            show(audit)
