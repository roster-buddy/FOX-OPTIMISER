"""Read-only time-resolved FoxCloud sample recovery.

Instantaneous samples are not measured interval energy. All integrations here
are labelled estimates, with gaps and timestamp assumptions retained.
"""
from datetime import datetime, timedelta, timezone
import hashlib
import json
import math
import os
from pathlib import Path
import sqlite3
import sys
import time
from urllib.request import Request, build_opener

import accounting
import financial_adapter as finance
from foxcloud_history import ORIGIN, NoRedirect

PATH='/op/v0/device/history/query'
VARIABLES={
    'batChargePower':'charge','batDischargePower':'discharge',
    'loadsPower':'load','gridConsumptionPower':'import','feedinPower':'export',
    'pvPower':'pv','meterPower2':'meter2','generationPower':'generation',
    'SoC':'soc','ResidualEnergy':'residual',
}
POWER=set(VARIABLES.values())-{'soc','residual'}
MAX_GAP=450
REPAIR_COOLDOWN_DAYS=7
REPAIR_LIMIT=6
MIN_SLOT_SECONDS=1710


def get_samples(credentials,start,end):
    key=credentials['apiKey']; serial=credentials['deviceSN']
    if not isinstance(key,str) or not key or not isinstance(serial,str) or not serial:
        raise ValueError('Missing credentials')
    if credentials.get('api_domain',ORIGIN).rstrip('/')!=ORIGIN or not 0<end-start<=86400:
        raise ValueError('Unexpected history origin/range')
    stamp=str(int(time.time()*1000))
    sig=hashlib.md5(rf'{PATH}\r\n{key}\r\n{stamp}'.encode()).hexdigest()
    body=dict(sn=serial,begin=int(start*1000),end=int(end*1000)-1,variables=list(VARIABLES))
    headers={'token':key,'timestamp':stamp,'signature':sig,'lang':'en',
             'Content-Type':'application/json','User-Agent':'FoxOptimiser read-only history'}
    req=Request(ORIGIN+PATH,data=json.dumps(body).encode(),headers=headers,method='POST')
    with build_opener(NoRedirect).open(req,timeout=45) as response:
        raw=response.read(4_000_001)
    if len(raw)>4_000_000:
        raise ValueError('History too large')
    obj=json.loads(raw)
    if not isinstance(obj,dict) or obj.get('errno')!=0:
        raise ValueError('History query rejected')
    result=obj.get('result')
    if not isinstance(result,list) or len(result)!=1 or not isinstance(result[0],dict):
        raise ValueError('Unexpected history result')
    if any(result[0].get(k) not in (None,serial) for k in ('sn','deviceSN')):
        raise ValueError('Unexpected inverter in result')
    return result[0].get('datas')


def uk_offset(ts):
    d=datetime.fromtimestamp(ts,timezone.utc)
    start=datetime.combine(finance.last_sunday(d.year,3),datetime.min.time(),timezone.utc)+timedelta(hours=1)
    stop=datetime.combine(finance.last_sunday(d.year,10),datetime.min.time(),timezone.utc)+timedelta(hours=1)
    return 3600 if start<=d<stop else 0


def parse_timestamp(value):
    if not isinstance(value,str) or len(value)>48:
        raise ValueError('Invalid history time')
    s=value.strip().replace(' GMT+','+').replace(' GMT-','-').replace(' UTC+','+').replace(' UTC-','-')
    if s.endswith(' BST'):
        s=s[:-4]+'+01:00'
    elif s.endswith((' GMT',' UTC')):
        s=s[:-4]+'+00:00'
    dt=datetime.fromisoformat(s.replace('Z','+00:00'))
    if dt.tzinfo is not None:
        return dt.timestamp(),'offset'
    # The plant is in the UK. Reject an ambiguous/missing local DST hour
    # rather than guess which occurrence a timestamp refers to.
    naive=dt.replace(tzinfo=timezone.utc).timestamp()
    options=[naive-offset for offset in (0,3600) if uk_offset(naive-offset)==offset]
    if len(options)!=1:
        raise ValueError('Ambiguous or missing UK local time')
    return options[0],'uk_assumed'


def parse_samples(result,start,end):
    if not isinstance(result,list):
        raise ValueError('Malformed history series')
    rows={}
    for series in result:
        if not isinstance(series,dict):
            continue
        key=VARIABLES.get(series.get('variable'))
        unit=series.get('unit')
        if key is None:
            continue
        if key in POWER:
            scale=1 if unit=='kW' else .001 if unit=='W' else None
        elif key=='soc':
            scale=1 if unit=='%' else None
        else:
            scale=1 if unit=='kWh' else .01 if unit=='0.01kWh' else None
        data=series.get('data')
        if scale is None or not isinstance(data,list):
            continue
        for item in data:
            try:
                if not isinstance(item,dict) or isinstance(item.get('value'),bool):
                    continue
                ts,quality=parse_timestamp(item['time'])
                v=float(item['value'])*scale
                if not start<=ts<end or not math.isfinite(v) or abs(v)>1000:
                    continue
                if key=='soc' and not 0<=v<=100 or key in {'charge','discharge','load','import','export','pv','residual'} and v<0:
                    continue
            except (ValueError,TypeError,KeyError,OverflowError):
                continue
            old=rows.get((ts,key))
            row=(ts,key,v,quality)
            if old and old!=row:
                raise ValueError('Conflicting sample')
            rows[ts,key]=row
    return sorted(rows.values())


def integrate(points,start,end,slots=False):
    """Trapezoids over short observed sample pairs only, never across gaps."""
    energy=seconds=0.0
    windows={}
    for (a,p),(b,q) in zip(points,points[1:]):
        if not 0<b-a<=MAX_GAP:
            continue
        lo=max(a,start);hi=min(b,end)
        while lo<hi:
            slot=int(lo//1800*1800)
            stop=min(hi,slot+1800) if slots else hi
            x=p+(q-p)*(lo-a)/(b-a)
            y=p+(q-p)*(stop-a)/(b-a)
            kwh=(x+y)/2*(stop-lo)/3600
            duration=stop-lo
            energy+=kwh;seconds+=duration
            if slots:
                item=windows.setdefault(slot,[0.0,0.0])
                item[0]+=kwh;item[1]+=duration
            lo=stop
    return energy,seconds,windows


def summary(rows,start,end):
    series={}
    quality=set()
    for ts,key,value,q in rows:
        series.setdefault(key,[]).append((ts,value));quality.add(q)
    power={}
    discharge_slots={}
    for key in sorted(POWER):
        points=series.get(key,[])
        energy,seconds,windows=integrate(points,start,end,slots=key=='discharge')
        power[key]=dict(samples=len(points),kwh=energy if seconds else None,coverageSeconds=seconds)
        if key=='discharge':
            discharge_slots={str(int(s)):dict(kwh=v[0],seconds=v[1]) for s,v in windows.items()}
    soc=series.get('soc',[])
    first=soc[0][1] if soc and 0<=soc[0][0]-start<=600 else None
    last=soc[-1][1] if soc and 0<end-soc[-1][0]<=600 else None
    return dict(expectedSeconds=end-start,quality=sorted(quality),power=power,socStart=first,socEnd=last,
                dischargeSlots=discharge_slots)


def repair_dates(path, end):
    """Rotate bounded retries through missing civil days; never invent readings."""
    earliest=finance.INSTALLATION
    recent=max(earliest,end-timedelta(days=3))
    if earliest>=recent:
        return []
    lo,hi=finance.civil_start(earliest),finance.civil_start(recent)
    with sqlite3.connect(path,timeout=30) as db:
        accounting.initialize(db)
        db.execute('CREATE TABLE IF NOT EXISTS foxcloud_repair_attempts (day TEXT PRIMARY KEY, attempted REAL NOT NULL)')
        attempts=dict(db.execute('SELECT day,attempted FROM foxcloud_repair_attempts'))
        windows=[]
        for metric in ('charge','discharge'):
            points=db.execute('SELECT time,value FROM foxcloud_samples WHERE metric=? AND time>=? AND time<=? ORDER BY time',
                              (metric,lo-MAX_GAP,hi+MAX_GAP)).fetchall()
            windows.append(integrate(points,lo,hi,slots=True)[2])
    # Retry older gaps weekly at most, including days the supplier no longer serves.
    cutoff=finance.civil_start(end-timedelta(days=REPAIR_COOLDOWN_DAYS))
    gaps=[]
    day=earliest
    while day<recent:
        a,b=finance.civil_start(day),finance.civil_start(day+timedelta(days=1))
        if any(w.get(t,[0,0])[1]<MIN_SLOT_SECONDS for t in range(a,b,1800) for w in windows):
            if attempts.get(day.isoformat(),0)<=cutoff:
                gaps.append(day)
        day+=timedelta(days=1)
    return sorted(gaps,key=lambda d:(attempts.get(d.isoformat(),0),-d.toordinal()))[:REPAIR_LIMIT]


def run(credentials,path,recent=False,now=None,repair=False):
    now=time.time() if now is None else now
    end=finance.london_date(now)
    earliest=max(finance.INSTALLATION,end-timedelta(days=3)) if recent else finance.INSTALLATION
    # Newest first: older history may expire, so recover recent days before
    # hitting the consecutive-error safeguard.
    dates=[end-timedelta(days=n) for n in range(1,(end-earliest).days+1)]
    repairs=repair_dates(path,end) if recent and repair else []
    saved=failed=consecutive=0
    for day in dates+repairs:
        if day in repairs:
            with sqlite3.connect(path,timeout=30) as db:
                db.execute('INSERT OR REPLACE INTO foxcloud_repair_attempts VALUES (?,?)',(day.isoformat(),now))
        start=finance.civil_start(day);stop=finance.civil_start(day+timedelta(days=1))
        pending=[]
        cursor=start
        try:
            while cursor<stop:
                until=min(cursor+86400,stop)
                pending.extend(parse_samples(get_samples(credentials,cursor,until),cursor,until))
                cursor=until
                time.sleep(1.1)
            if not pending:
                raise ValueError('No usable history samples')
        except Exception:
            failed+=1;consecutive+=1
            print(f'FoxCloud samples {day}: unavailable; existing samples retained',flush=True)
            if consecutive>=3:
                print('Stopping after three consecutive unavailable days to avoid repeated requests.',flush=True)
                break
        else:
            with sqlite3.connect(path,timeout=30) as db:
                accounting.initialize(db)
                # Historical repairs fill holes without replacing stored observations.
                action='IGNORE' if day in repairs else 'REPLACE'
                db.executemany(f'INSERT OR {action} INTO foxcloud_samples VALUES (?,?,?,?,?)',
                               [(*row,now) for row in pending])
                rows=db.execute('SELECT time,metric,value,quality FROM foxcloud_samples WHERE time>=? AND time<? ORDER BY time,metric',(start,stop)).fetchall()
                report=summary(rows,start,stop)
                db.execute('INSERT OR REPLACE INTO foxcloud_sample_days VALUES (?,?,?)',
                           (day.isoformat(),json.dumps(report,allow_nan=False),now))
            print(f'FoxCloud samples {day}: {len(pending)} valid dated samples',flush=True)
            saved+=1;consecutive=0
    print(f'FoxCloud sample refresh: {saved} days saved, {failed} days unavailable; no battery commands sent.')
    if not saved:
        raise ValueError('No history recovered')
    return saved


def main():
    os.umask(0o077)
    try:
        credentials=json.loads(sys.stdin.read(16384))
        run(credentials,Path(os.environ.get('FOX_MONITOR_DATA','/data'))/'readings.sqlite3',recent='--recent' in sys.argv,repair='--repair' in sys.argv)
    except Exception as exc:
        print('FoxCloud sample refresh unavailable ('+type(exc).__name__+'); previous records retained.',file=sys.stderr)
        sys.exit(1)


if __name__=='__main__':
    main()
