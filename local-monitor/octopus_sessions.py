"""Read-only Octoplus session observations from HA; never price or join events."""
from datetime import datetime
import json
import hashlib
import re

ENTITY = re.compile(r'^(event|sensor)\.octopus_energy_(.+)_octoplus_(power_down_events|power_up_events|weekend_happy_hour_tokens|saving_session_events|free_electricity_session_events)$')
KINDS = {'TURN_DOWN':'powerDown','TURN_UP':'powerUp','WEEKEND_HAPPY_HOUR':'happyHour'}
MAX_ROWS = 2000


def timestamp(value):
    if not isinstance(value,str) or len(value)>64:
        return None
    try:
        d = datetime.fromisoformat(value.replace('Z','+00:00'))
        return int(d.timestamp()*1000) if d.tzinfo is not None and 2020<=d.year<=2100 else None
    except (ValueError,OverflowError,OSError):
        return None


def integer(value):
    if type(value) is int and 0<=value<=100000000:
        return value
    if isinstance(value,str) and re.fullmatch(r'[0-9]{1,8}',value):
        return int(value)
    return None


def normalize_event(row, family, status):
    if not isinstance(row,dict):
        return None
    start,end = timestamp(row.get('start')),timestamp(row.get('end'))
    if start is None or end is None or not 0<end-start<=24*3600*1000:
        return None
    explicit = row.get('event_type',row.get('eventType'))
    kind = KINDS.get(explicit) if isinstance(explicit,str) else None
    if family=='down':
        if kind not in (None,'powerDown'):
            return None
        kind='powerDown'
    else:
        if kind=='powerDown':
            return None
        # The available bookable slots are not necessarily confirmed. An
        # undifferentiated Power Up event is not evidence of a booked HH.
        kind=kind or 'powerUpOrHappyHour'
    availability=row.get('availability')
    return dict(kind=kind,status=status,start=start,end=end,
                tokenCost=integer(row.get('token_cost')),
                rewardedOctopoints=integer(row.get('rewarded_octopoints')) if status=='joined' else None,
                availability=availability if availability in ('AVAILABLE','LOW','FULL') else None)


def normalize(states):
    payload=dict(quality='ha_octoplus_observations', powerDownUpdatedAt=None,
                 powerUpUpdatedAt=None,tokensUpdatedAt=None,tokens=None,
                 events=[],multipleAccounts=False)
    groups={}
    for s in states:
        if not isinstance(s,dict):
            continue
        name=s.get('entity_id')
        m=ENTITY.fullmatch(name) if isinstance(name,str) else None
        if m:
            groups.setdefault(m[2],{})[m[3]]=s
    if len(groups)!=1:
        payload['multipleAccounts']=len(groups)>1
        return payload
    account,sensors=next(iter(groups.items()))
    payload['_accountScope']=hashlib.sha256(account.encode()).hexdigest()
    token=sensors.get('weekend_happy_hour_tokens',{})
    value=integer(token.get('state'))
    if value is not None:
        payload['tokens']=value
        payload['tokensUpdatedAt']=timestamp(token.get('last_reported') or token.get('last_updated'))
    unique={}
    for family,key,new,old in [('down','powerDownUpdatedAt','power_down_events','saving_session_events'),
                               ('up','powerUpUpdatedAt','power_up_events','free_electricity_session_events')]:
        sensor=sensors.get(new) or sensors.get(old)
        if not sensor:
            continue
        updated=timestamp(sensor.get('state'))
        a=sensor.get('attributes')
        if updated is None or not isinstance(a,dict):
            continue
        fields=(('joined_events','joined'),('available_events','available'),('events','reported'))
        if not any(isinstance(a.get(k),list) for k,_ in fields):
            continue
        payload[key]=updated
        for field,status in fields:
            rows=a.get(field)
            if not isinstance(rows,list):
                continue
            for row in rows[:MAX_ROWS]:
                event=normalize_event(row,family,status)
                if event is None:
                    continue
                # Keep explicit joined status ahead of generic observations or
                # available slots for the same family and exact period.
                identity=(family,event['start'],event['end'])
                rank={'reported':0,'available':1,'joined':2}
                if identity not in unique or rank[status]>rank[unique[identity]['status']]:
                    unique[identity]=event
    payload['events']=sorted(unique.values(),key=lambda r:(r['start'],r['kind']))
    return payload


def initialize(db):
    db.execute('''CREATE TABLE IF NOT EXISTS octopus_session_history
                (account_scope TEXT NOT NULL,kind TEXT NOT NULL,start INTEGER NOT NULL,end INTEGER NOT NULL,
                 payload TEXT NOT NULL,last_seen REAL NOT NULL,
                 PRIMARY KEY(account_scope,kind,start,end))''')


def retain(db, current, now):
    """Preserve ended observations, not expired unbooked offers or future plans.

    Source times remain in payload; retained dates are historic observations,
    not claims of earned credits or current eligibility.
    """
    now_ms=int(now*1000)
    current=dict(current)
    scope=current.pop('_accountScope',None)
    for event in current['events']:
        if scope and event['end']<=now_ms and event['status'] in ('joined','reported'):
            db.execute('INSERT OR REPLACE INTO octopus_session_history VALUES (?,?,?,?,?,?)',
                       (scope,event['kind'],event['start'],event['end'],json.dumps(event),now))
    events={(e['kind'],e['start'],e['end']):dict(e,archived=False)
            for e in current['events'] if e['status']!='available' or e['end']>now_ms}
    if scope and not current['multipleAccounts']:
        for kind,start,end,payload,last_seen in db.execute(
                'SELECT kind,start,end,payload,last_seen FROM octopus_session_history WHERE account_scope=? ORDER BY start',(scope,)):
            key=(kind,start,end)
            if key not in events:
                events[key]=dict(json.loads(payload),archived=True,lastSeen=int(last_seen*1000))
    current['events']=sorted(events.values(),key=lambda e:(e['start'],e['kind']))
    return current
