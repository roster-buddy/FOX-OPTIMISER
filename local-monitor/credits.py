"""Import explicitly dated bill credits from private JSON stdin, never infer them.

Format: [{"id":"stable-line-id","day":"2026-11-05","kind":"charge-pack","gbp":1.23}].
Signed adjustments supported. Same id may be rerun unchanged, not silently moved.
No network or hardware access. No bill identifier returned by API.
"""
from datetime import date
import json
import os
from pathlib import Path
import sqlite3
import sys
import accounting


def save(db, entries):
    if not isinstance(entries,list) or not entries or len(entries)>10000:
        raise ValueError('Credit lines needed')
    accounting.initialize(db)
    for item in entries:
        token,day,kind,amount=(item[k] for k in ('id','day','kind','gbp'))
        if not isinstance(token,str) or not token or len(token)>120:
            raise ValueError('Stable line identifier required')
        if date.fromisoformat(day).isoformat()!=day or kind!='charge-pack' or not accounting.number(amount):
            raise ValueError('Dated Charge Pack amount required')
        old=db.execute('SELECT day,kind,amount FROM bill_credits WHERE id=?',(token,)).fetchone()
        if old is not None and old!=(day,kind,amount):
            raise ValueError('Existing credit differs; use a distinct signed correction line')
        db.execute('INSERT OR IGNORE INTO bill_credits VALUES (?,?,?,?)',(token,day,kind,amount))


if __name__=='__main__':
    os.umask(0o077)
    try:
        path=Path(os.environ.get('FOX_MONITOR_DATA','/data'))/'readings.sqlite3'
        with sqlite3.connect(path,timeout=30) as db:
            save(db,json.load(sys.stdin))
        print('Explicit dated credit lines saved.')
    except Exception:
        print('Credit import rejected; no adjustments committed.',file=sys.stderr)
        sys.exit(1)
