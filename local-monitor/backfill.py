"""One-off Octopus REST backfill. Credentials arrive on stdin, never in argv/files."""
import base64
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import sqlite3
import sys
from urllib.parse import urlencode, urlsplit, quote
from urllib.request import Request, build_opener, HTTPRedirectHandler
import accounting

ORIGIN = 'https://api.octopus.energy'
START = '2026-10-04T23:00:00Z'  # 5 October midnight in Europe/London (BST).
METERS = {'import':'2700009509108', 'export':'2700016058190'}
SERIAL = '25L3675750'


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *_args):
        return None


def get(url, key):
    parsed = urlsplit(url)
    if parsed.scheme != 'https' or parsed.netloc != 'api.octopus.energy' or not parsed.path.startswith('/v1/') or parsed.fragment:
        raise ValueError('Unexpected API origin')
    auth = base64.b64encode((key+':').encode()).decode()
    request = Request(url, headers={'Authorization':'Basic '+auth})
    with build_opener(NoRedirect).open(request, timeout=45) as response:
        raw = response.read(4_000_001)
    if len(raw) > 4_000_000:
        raise ValueError('Response too large')
    return json.loads(raw)


def pages(url, key):
    rows, seen = [], set()
    while url:
        if url in seen or len(seen) >= 100:
            raise ValueError('Invalid pagination')
        seen.add(url)
        data = get(url, key)
        if not isinstance(data.get('results'),list):
            raise ValueError('Invalid API list')
        rows.extend(data['results'])
        url = data.get('next')
    return rows


def consumption(rows, start, end):
    result = {}
    for row in rows:
        s,e = accounting.timestamp(row['interval_start']), accounting.timestamp(row['interval_end'])
        v = row['consumption']
        if s < start or e > end:
            continue
        if e-s != 1800 or s % 1800 or not accounting.number(v) or v < 0:
            raise ValueError('Invalid meter interval')
        item = (s,e,v)
        if s in result and result[s] != item:
            raise ValueError('Conflicting meter readings')
        result[s] = item
    return sorted(result.values())


def export_rates(agreements, key, start, end):
    result = set()
    for agreement in agreements:
        a = max(start,accounting.timestamp(agreement['valid_from']))
        b = min(end,accounting.timestamp(agreement['valid_to']) if agreement.get('valid_to') else end)
        if b <= a:
            continue
        tariff = agreement['tariff_code']
        product = tariff.split('-',2)[2].rsplit('-',1)[0]
        query = urlencode({'period_from':datetime.fromtimestamp(a,timezone.utc).isoformat(),
                           'period_to':datetime.fromtimestamp(b,timezone.utc).isoformat(),'page_size':25000})
        url = ORIGIN+'/v1/products/'+quote(product,safe='')+'/electricity-tariffs/'+quote(tariff,safe='')+'/standard-unit-rates/?'+query
        for rate in pages(url,key):
            s = max(a,accounting.timestamp(rate['valid_from']))
            e = min(b,accounting.timestamp(rate['valid_to']) if rate.get('valid_to') else b)
            value = rate['value_inc_vat']
            if not accounting.number(value):
                raise ValueError('Invalid export rate')
            if e > s:
                result.add((s,e,value/100))
    return sorted(result)


def run(credentials, path):
    key, account = credentials['api_key'], credentials['account_id']
    start, end = accounting.timestamp(START), datetime.now(timezone.utc).timestamp()
    account_data = get(ORIGIN+'/v1/accounts/'+quote(account,safe='')+'/',key)
    found = {}
    for prop in account_data.get('properties',[]):
        for meter in prop.get('electricity_meter_points',[]):
            for direction,mpan in METERS.items():
                if meter.get('mpan') == mpan and meter.get('is_export') is (direction=='export') and SERIAL in [m.get('serial_number') for m in meter.get('meters',[])]:
                    found[direction] = meter
    if set(found) != set(METERS):
        raise ValueError('Expected meters not on account')
    downloaded = {}
    query = urlencode({'period_from':START,'period_to':datetime.fromtimestamp(end,timezone.utc).isoformat(),'page_size':25000})
    for direction,mpan in METERS.items():
        print('Downloading '+direction+' readings from 5 October 2026…',flush=True)
        url = ORIGIN+'/v1/electricity-meter-points/'+mpan+'/meters/'+SERIAL+'/consumption/?'+query
        downloaded[direction] = consumption(pages(url,key),start,end)
    rates = export_rates(found['export'].get('agreements',[]),key,start,end)
    # Commit only after all requests and validation succeed. Existing cost records stay intact.
    with sqlite3.connect(path,timeout=30) as db:
        accounting.initialize(db)
        for direction,rows in downloaded.items():
            db.executemany('INSERT OR REPLACE INTO raw_meter_intervals VALUES (?,?,?,?)',
                           [(direction,s,e,v) for s,e,v in rows])
        db.executemany('INSERT OR REPLACE INTO historical_export_rates VALUES (?,?,?)',rates)
    for direction,rows in downloaded.items():
        print(direction.title()+': '+str(len(rows))+' half-hour readings saved'+
              ('; '+datetime.fromtimestamp(rows[0][0],timezone.utc).isoformat()+' → '+datetime.fromtimestamp(rows[-1][1],timezone.utc).isoformat() if rows else '; none returned'))
    print(str(len(rates))+' historical export rate periods saved. Import prices await verified Intelligent charging adjustments. No battery savings inferred.')


def main():
    os.umask(0o077)
    try:
        credentials = json.loads(sys.stdin.read(16384))
        run(credentials,Path(os.environ.get('FOX_MONITOR_DATA','/data'))/'readings.sqlite3')
    except Exception:
        # Never include exceptions, response bodies, keys or account details in console output.
        print('Backfill failed; no new batch committed. Check Octopus access, internet connection and meter availability.',file=sys.stderr)
        sys.exit(1)


if __name__=='__main__':
    main()
