"""Recover retained dated Octopus cost batches from HA recorder, using GET only.

No generic history proxy, no arbitrary entity queries, no credentials in output.
All source intervals must pass the same validator used by the live collector.
"""
from datetime import datetime, timedelta, timezone
import json
import os
import sqlite3
import sys
from urllib.parse import urlencode
from urllib.request import Request, build_opener
import accounting
import server

KEYS = ('previous_import_cost', 'previous_export_income')


def fetch(config, start, end):
    params = urlencode({'filter_entity_id': ','.join(server.SENSORS[k] for k in KEYS),
                        'end_time': end.isoformat()})
    url = config['ha_url']+'/api/history/period/'+start.isoformat()+'?'+params
    # Full attributes required for charges. Never use minimal_response.
    request = Request(url, headers={'Authorization': 'Bearer '+config['token']}, method='GET')
    with build_opener(server.NoRedirect).open(request, timeout=45) as response:
        payload = response.read(8_000_001)
    if len(payload)>8_000_000:
        raise ValueError('History too large')
    groups = json.loads(payload)
    if not isinstance(groups,list) or any(not isinstance(g,list) for g in groups):
        raise ValueError('Invalid history response')
    return groups


def recover(config, path, now=None, days=14):
    now = now or datetime.now(timezone.utc)
    if not 1 <= days <= 30:
        raise ValueError('Invalid history range')
    start = now-timedelta(days=days)
    allowed = {server.SENSORS[k]:k for k in KEYS}
    batches = {}
    while start < now:
        end = min(start+timedelta(days=1),now)
        for group in fetch(config,start,end):
            for row in group:
                if not isinstance(row,dict) or row.get('entity_id') not in allowed:
                    continue
                batch = accounting.extract(row.get('attributes',{}))
                if not batch or batch['rows'][-1]['end'] > now.timestamp():
                    continue
                key = (allowed[row['entity_id']], batch['rows'][0]['start'])
                try:
                    stamp = accounting.timestamp(row.get('last_updated'))
                except (ValueError, TypeError, OverflowError):
                    continue
                if stamp > now.timestamp():
                    continue
                # Latest dated revision of each provider batch wins.
                old = batches.get(key)
                if old is None or stamp > old[0]:
                    batches[key] = (stamp,batch)
                elif stamp == old[0] and batch != old[1]:
                    raise ValueError('Conflicting history batch')
        start=end
    with sqlite3.connect(path,timeout=30) as db:
        accounting.initialize(db)
        for (key,_), (_,batch) in sorted(batches.items(),key=lambda x:x[1][0]):
            direction = 'import' if key == 'previous_import_cost' else 'export'
            # Recorder may be older than the live collector's correction.
            # Fill missing intervals only; never overwrite the existing ledger.
            rows=batch['rows']
            if rows[0]['start'] < now.timestamp()-400*86400:
                continue
            db.executemany('INSERT OR IGNORE INTO meter_intervals VALUES (?,?,?,?,?)',
                           [(direction,r['start'],r['end'],r['energy'],r['rate']) for r in rows])
            db.execute('INSERT OR IGNORE INTO meter_batches VALUES (?,?,?,?)',
                       (direction,rows[0]['start'],rows[-1]['end'],batch['standing']))
    return len(batches)


def main():
    os.umask(0o077)
    try:
        config=json.loads((server.DATA/'config.json').read_text())
        count=recover(config,server.DATA/'readings.sqlite3')
        print('Home Assistant recorder: '+str(count)+' validated dated cost batches found; missing intervals filled only.')
    except Exception:
        print('Recorder history unavailable; existing data retained. Live polling will continue.',file=sys.stderr)
        sys.exit(1)


if __name__=='__main__':
    main()
