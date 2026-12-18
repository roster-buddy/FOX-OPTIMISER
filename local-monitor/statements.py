"""Import private statement totals; never distribute billed totals into intervals."""
from datetime import date
import json
import os
from pathlib import Path
import sqlite3
import sys
import accounting


def save(db,entries):
    if not isinstance(entries,list) or not 1<=len(entries)<=1000:
        raise ValueError('Statement lines required')
    accounting.initialize(db)
    for row in entries:
        ident,start,end=(row[k] for k in ('id','startDay','endDay'))
        values=tuple(row[k] for k in ('importKwh','importGbp','exportKwh','exportGbp','standingGbp'))
        if (not isinstance(ident,str) or not 1<=len(ident)<=120 or
            date.fromisoformat(start).isoformat()!=start or date.fromisoformat(end).isoformat()!=end or
            end<=start or not all(accounting.number(v) for v in values) or min(values[0],values[2],values[4])<0):
            raise ValueError('Invalid bill period')
        previous=db.execute('SELECT start_day,end_day,import_kwh,import_gbp,export_kwh,export_gbp,standing_gbp FROM bill_periods WHERE id=?',(ident,)).fetchone()
        data=(start,end,*values)
        if previous and previous!=data:
            raise ValueError('Conflicting statement reference')
        db.execute('INSERT OR IGNORE INTO bill_periods VALUES (?,?,?,?,?,?,?,?)',(ident,*data))


if __name__=='__main__':
    os.umask(0o077)
    try:
        with sqlite3.connect(Path(os.environ.get('FOX_MONITOR_DATA','/data'))/'readings.sqlite3',timeout=30) as db:
            save(db,json.load(sys.stdin))
        print('Statement totals saved separately from estimates.')
    except Exception:
        print('Statement import rejected; existing records retained.',file=sys.stderr)
        sys.exit(1)
