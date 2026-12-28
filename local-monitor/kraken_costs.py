"""Octopus GraphQL supplier cost estimates, separate from verified ledger.

Credentials arrive over private stdin, never persisted or logged. The only
mutation is authentication; all subsequent requests are read-only queries.
The API's monetary amounts are fractional pence, NOT pounds. Import energy
must match the stored utility meter. Labels are supplier billing categories,
not physical device measurements or battery source costs.
"""
from collections import Counter
from datetime import datetime, timezone, timedelta
from decimal import Decimal, InvalidOperation
import json
import os
from pathlib import Path
import sqlite3
import sys
import time
from urllib.request import Request, build_opener, HTTPRedirectHandler
from urllib.error import HTTPError, URLError
import accounting

URL='https://api.octopus.energy/v1/graphql/'
FIELDS=('homeLow','homeStandard','evLow','evStandard')
LABELS={'Home Low Rate':'homeLow','Home Standard Rate':'homeStandard',
        'EV Low Rate':'evLow','EV Standard Rate':'evStandard'}
AUTH='mutation($key:String!){obtainKrakenToken(input:{APIKey:$key}){token}}'
QUERY='''query($account:String!,$filters:[UtilityFiltersInput!],$from:DateTime,$to:DateTime,$cursor:String){
 account(accountNumber:$account){properties{
 measurements(first:250,utilityFilters:$filters,startAt:$from,endAt:$to,timezone:"Europe/London",after:$cursor){
 edges{node{value unit ... on IntervalMeasurementType{startAt endAt}
 metaData{statistics{label type value costInclTax{costCurrency estimatedAmount}}}}}
 pageInfo{hasNextPage endCursor}
 }}}}
'''


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self,*args):
        return None


def request(query,variables,token=None):
    headers={'Content-Type':'application/json'}
    if token:
        headers['Authorization']='Bearer '+token
    req=Request(URL,data=json.dumps(dict(query=query,variables=variables)).encode(),
                headers=headers,method='POST')
    for attempt in range(3):
        try:
            with build_opener(NoRedirect).open(req,timeout=45) as response:
                raw=response.read(8_000_001)
            break
        except (HTTPError,URLError,TimeoutError) as exc:
            if attempt==2 or (isinstance(exc,HTTPError) and exc.code not in (429,500,502,503,504)):
                raise
            time.sleep(2**(attempt+1))
    if len(raw)>8_000_000:
        raise ValueError('Response too large')
    result=json.loads(raw)
    if not isinstance(result,dict) or result.get('errors') or not isinstance(result.get('data'),dict):
        raise ValueError('Supplier API rejected the request')
    return result['data']


def decimal(value):
    if isinstance(value,bool) or not isinstance(value,(int,float,str)):
        raise ValueError('Invalid decimal')
    try:
        d=Decimal(str(value))
    except InvalidOperation:
        raise ValueError('Invalid decimal')
    if not d.is_finite() or abs(d)>Decimal('10000000'):
        raise ValueError('Invalid decimal range')
    return d


def cost(stat):
    money=stat.get('costInclTax')
    if not isinstance(money,dict) or money.get('costCurrency')!='GBP':
        raise ValueError('Tax-inclusive GBP estimate required')
    return decimal(money.get('estimatedAmount'))/100


def parse_node(node):
    """Accept sparse known categories only if their energy reconciles to the meter."""
    start=accounting.timestamp(node['startAt'])
    end=accounting.timestamp(node['endAt'])
    energy=decimal(node['value'])
    if node.get('unit','').lower()!='kwh' or start%1800 or end-start!=1800 or energy<0:
        raise ValueError('Not a half-hour electricity measurement')
    categories={}
    standing=None
    for stat in node['metaData']['statistics']:
        kind=stat.get('type')
        if kind=='CONSUMPTION_COST':
            label=LABELS.get(stat.get('label'))
            if not label or label in categories:
                raise ValueError('Unrecognised or duplicate pricing category')
            kwh=decimal(stat['value'])
            gbp=cost(stat)
            if kwh<0 or (kwh==0 and gbp!=0):
                raise ValueError('Invalid category energy/cost')
            categories[label]=(kwh,gbp)
        elif kind=='STANDING_CHARGE_COST':
            if standing is not None:
                raise ValueError('Duplicate standing charge')
            standing=cost(stat)
            if standing<0:
                raise ValueError('Invalid standing charge')
    if not categories or abs(sum(v[0] for v in categories.values())-energy)>Decimal('0.000001'):
        raise ValueError('Category energies do not equal total electricity')
    # Kraken omits inactive consumption categories (e.g. Home Low during
    # a standard-rate interval). With at least one explicit category and
    # the entire measured energy reconciled, omitted known categories have
    # no allocated consumption. Only sum monetary values actually supplied.
    # Explicit null/inconsistent costs and unknown labels were rejected above.
    zero=(Decimal(0),Decimal(0))
    return (start,end,float(energy),*(float(v) for key in FIELDS for v in categories.get(key,zero)),
            float(standing) if standing is not None else None)


def iso(timestamp):
    return datetime.fromtimestamp(timestamp,timezone.utc).isoformat()


def fetch_range(token,account,mpan,start,end,diagnostics=None):
    cursor=None
    seen=set()
    rows={}
    while True:
        variables=dict(account=account,filters=[dict(electricityFilters=dict(
            marketSupplyPointId=mpan,readingFrequencyType='THIRTY_MIN_INTERVAL',
            readingDirection='CONSUMPTION'))],**{'from':iso(start),'to':iso(end)},cursor=cursor)
        data=request(QUERY,variables,token)
        props=data['account']['properties']
        if not isinstance(props,list):
            raise ValueError('Invalid property list')
        # Only one property may return readings for the specified import MPAN.
        connections=[p['measurements'] for p in props if p.get('measurements') and
                     (p['measurements'].get('edges') or p['measurements'].get('pageInfo',{}).get('hasNextPage'))]
        if not connections:
            break
        if len(connections)!=1:
            raise ValueError('Ambiguous meter measurements')
        conn=connections[0]
        for edge in conn['edges']:
            try:
                row=parse_node(edge['node'])
            except (TypeError,KeyError,ValueError,AttributeError,OverflowError) as exc:
                # Report only fixed validation categories, not provider response
                # bodies, exception text, identifiers or credentials.
                if diagnostics is not None:
                    known={
                        'Category energies do not equal total electricity':'energy split mismatch',
                        'Unrecognised or duplicate pricing category':'unknown/duplicate tariff category',
                        'Tax-inclusive GBP estimate required':'missing tax-inclusive GBP cost',
                        'Invalid category energy/cost':'invalid category energy/cost',
                        'Not a half-hour electricity measurement':'invalid interval',
                        'Duplicate standing charge':'duplicate standing charge',
                        'Invalid standing charge':'invalid standing charge',
                    }
                    diagnostics[known.get(str(exc),'other invalid metadata')]+=1
                continue
            s,e=row[:2]
            if s<start or e>end:
                continue
            if s in rows and rows[s]!=row:
                raise ValueError('Conflicting duplicate measurement')
            rows[s]=row
        page=conn['pageInfo']
        if not page['hasNextPage']:
            break
        cursor=page['endCursor']
        if not cursor or cursor in seen or len(seen)>=20:
            raise ValueError('Invalid pagination')
        seen.add(cursor)
    return rows


def refresh_credits(credentials,path,token=None):
    import kraken_rewards
    if token is None:
        token=request(AUTH,dict(key=credentials['api_key']))['obtainKrakenToken']['token']
    rewards=kraken_rewards.read_transactions(request,token,credentials['account_id'],'2026-10-01')
    rewards=[r for r in rewards if r[1]>='2026-10-05' or r[2]=='weekend-happy-hour']
    with sqlite3.connect(path,timeout=30) as db:
        kraken_rewards.save(db,rewards,snapshot=True)
    print(str(len(rewards))+' explicitly titled credit transactions checked; posted credits count regardless of statement issuance; statement duplicates reconciled.')
    return len(rewards)


def run(credentials,path,recent=False):
    import backfill
    with sqlite3.connect(path) as db:
        accounting.initialize(db)
        limits=db.execute("SELECT MIN(start),MAX(end) FROM raw_meter_intervals WHERE direction='import'").fetchone()
        if limits[0] is None:
            raise ValueError('Backfill meter energy before costs')
    start,end=limits
    if recent:
        start=max(start,end-21*86400)
    token=request(AUTH,dict(key=credentials['api_key']))['obtainKrakenToken']['token']
    if not isinstance(token,str) or not token:
        raise ValueError('No authentication token')
    # Refresh account credits independently of whether new cost intervals match.
    try:
        refresh_credits(credentials,path,token)
    except Exception:
        print('Automatic reward lookup unavailable; previously stored credits retained.',file=sys.stderr)
    pending={}
    diagnostics=Counter()
    cursor=start
    while cursor<end:
        until=min(end,cursor+7*86400)
        rows=fetch_range(token,credentials['account_id'],backfill.METERS['import'],cursor,until,diagnostics=diagnostics)
        pending.update(rows)
        print('Supplier estimates: '+iso(cursor)[:10]+' to '+iso(until)[:10]+' · '+str(len(rows))+' valid intervals',flush=True)
        cursor=until
    matched=0
    with sqlite3.connect(path,timeout=30) as db:
        accounting.initialize(db)
        for row in pending.values():
            s,e,energy=row[:3]
            reference=db.execute("SELECT end,energy FROM raw_meter_intervals WHERE direction='import' AND start=?",(s,)).fetchone()
            if reference is None or reference[0]!=e or abs(reference[1]-energy)>1e-6:
                diagnostics['meter interval missing or changed']+=1
                continue
            db.execute('INSERT OR REPLACE INTO kraken_import_estimates VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)',(*row,time.time()))
            matched+=1
    print(str(matched)+' supplier-estimated intervals matched meter energy; existing verified prices unchanged.')
    if diagnostics:
        print('Skipped intervals: '+json.dumps(dict(diagnostics),sort_keys=True))
    if not matched:
        raise ValueError('No tax-inclusive supplier estimates matched the meter')
    return matched


def main():
    os.umask(0o077)
    try:
        credentials=json.loads(sys.stdin.read(16384))
        run(credentials,Path(os.environ.get('FOX_MONITOR_DATA','/data'))/'readings.sqlite3',
            recent='--recent' in sys.argv)
    except Exception:
        print('Supplier estimate retrieval failed. Previously stored data retained; no credentials printed.',file=sys.stderr)
        sys.exit(1)


if __name__=='__main__':
    main()
