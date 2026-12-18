"""Read-only FoxCloud monthly report importer; daily values, not interval flows."""
import calendar
from datetime import date, timedelta
import hashlib
import json
import os
from pathlib import Path
import sqlite3
import sys
import time
from urllib.request import Request, build_opener, HTTPRedirectHandler

import accounting
import financial_adapter

ORIGIN='https://www.foxesscloud.com'
PATH='/op/v0/device/report/query'
VARIABLES={
    'chargeEnergyToTal':'charge',
    'dischargeEnergyToTal':'discharge',
    'loads':'load',
    'gridConsumption':'import',
    'feedin':'export',
    'generation':'generation',
    'PVEnergyTotal':'pv',
}


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self,*args):
        return None


def get_report(credentials,year,month):
    key=credentials['apiKey']
    serial=credentials['deviceSN']
    if not isinstance(key,str) or not key or not isinstance(serial,str) or not serial:
        raise ValueError('Missing FoxCloud credentials')
    if credentials.get('api_domain',ORIGIN).rstrip('/')!=ORIGIN:
        raise ValueError('Unexpected FoxCloud API origin')
    if not 1<=month<=12 or not 2000<=year<=2100:
        raise ValueError('Invalid report month')
    stamp=str(int(time.time()*1000))
    signature=hashlib.md5(rf'{PATH}\r\n{key}\r\n{stamp}'.encode()).hexdigest()
    headers={'token':key,'timestamp':stamp,'signature':signature,'lang':'en','Content-Type':'application/json'}
    body=dict(sn=serial,year=year,month=month,dimension='month',variables=list(VARIABLES))
    # FoxESS uses POST for its fixed report query; never call a setting endpoint.
    req=Request(ORIGIN+PATH,data=json.dumps(body).encode(),headers=headers,method='POST')
    with build_opener(NoRedirect).open(req,timeout=45) as response:
        raw=response.read(2_000_001)
    if len(raw)>2_000_000:
        raise ValueError('Report too large')
    response=json.loads(raw)
    if not isinstance(response,dict) or response.get('errno')!=0:
        raise ValueError('FoxCloud rejected report query')
    return response['result']


def parse_report(result,year,month,start,end):
    """Indexed month values represent calendar days. Null/invalid values stay missing."""
    if not isinstance(result,list):
        raise ValueError('Malformed monthly report')
    last=calendar.monthrange(year,month)[1]
    seen=set()
    rows=[]
    for item in result:
        if not isinstance(item,dict):
            raise ValueError('Malformed report series')
        name=item.get('variable')
        if name not in VARIABLES:
            continue
        if name in seen:
            raise ValueError('Duplicate report variable')
        seen.add(name)
        values=item.get('values')
        if item.get('unit')!='kWh' or not isinstance(values,list) or len(values)>last:
            raise ValueError('Unsupported unit or daily report shape')
        for n,value in enumerate(values,1):
            day=date(year,month,n)
            if start<=day<end and accounting.number(value) and 0<=value<=10000:
                rows.append((day.isoformat(),VARIABLES[name],float(value)))
    return rows


def months(start,end):
    current=start.replace(day=1)
    while current<end:
        yield current.year,current.month
        current=(current.replace(day=28)+timedelta(days=4)).replace(day=1)


def run(credentials,path,recent=False,now=None):
    now=time.time() if now is None else now
    end=financial_adapter.london_date(now) # Exclude unfinished current day.
    start=financial_adapter.INSTALLATION
    if recent:
        start=max(start,end-timedelta(days=14))
    pending=[]
    for year,month in months(start,end):
        data=get_report(credentials,year,month)
        rows=parse_report(data,year,month,start,end)
        pending.extend(rows)
        print(f'FoxCloud report {year:04d}-{month:02d}: {len(rows)} dated energy values',flush=True)
    if not pending:
        raise ValueError('No dated energy values')
    # Commit after fetching all months; never delete existing records on missing data.
    with sqlite3.connect(path,timeout=30) as db:
        accounting.initialize(db)
        db.executemany('INSERT OR REPLACE INTO foxcloud_daily VALUES (?,?,?,?)',
                       [(*row,now) for row in pending])
    print(f'FoxCloud reports saved: {len(pending)} dated values from {len({r[0] for r in pending})} days; no battery commands sent.')
    return len(pending)


def main():
    os.umask(0o077)
    try:
        c=json.loads(sys.stdin.read(16384))
        run(c,Path(os.environ.get('FOX_MONITOR_DATA','/data'))/'readings.sqlite3',recent='--recent' in sys.argv)
    except Exception as exc:
        # Never log the device identifier, credentials, response body or URL.
        print('FoxCloud historical report unavailable ('+type(exc).__name__+'); previous records retained.',file=sys.stderr)
        sys.exit(1)


if __name__=='__main__':
    main()
