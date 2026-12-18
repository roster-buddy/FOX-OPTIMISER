"""Optional read-only finalised Charge Pack reward recovery.

Provider transaction IDs remain local. Statement lines remain immutable.
On a date with statement evidence, only extend it if every statement amount
is matched by the provider's transaction multiset. Conflicts are surfaced,
not double-counted. Unknown titles and unissued/reversed entries are ignored.
"""
from collections import Counter, defaultdict
from datetime import date
from decimal import Decimal
import accounting

QUERY='''query($account:String!,$cursor:String){
 account(accountNumber:$account){transactions(first:100,after:$cursor){
 edges{node{__typename ... on Credit{id postedDate title amount isIssued isReversed isHeld}}}
 pageInfo{hasNextPage endCursor}
 }}}
'''


def read_transactions(request,token,account,earliest):
    """No account data other than explicitly titled credit lines is retained."""
    cursor=None
    seen=set()
    entries={}
    while True:
        data=request(QUERY,dict(account=account,cursor=cursor),token)
        conn=data['account']['transactions']
        for edge in conn['edges']:
            item=edge['node']
            title=item.get('title')
            if item.get('__typename')!='Credit' or not isinstance(title,str) or title.strip().casefold()!='charge pack reward':
                continue
            day=item['postedDate']
            value=item['amount']
            ident=item['id']
            if (date.fromisoformat(day).isoformat()!=day or not isinstance(ident,str) or
                not ident or len(ident)>120 or not isinstance(value,int) or isinstance(value,bool) or value==0):
                raise ValueError('Invalid credit transaction')
            if day<earliest:
                continue
            if not all(isinstance(item.get(k),bool) for k in ('isIssued','isReversed','isHeld')):
                raise ValueError('Unknown credit validity')
            active=item['isIssued'] and not item['isReversed'] and not item['isHeld']
            row=(ident,day,abs(value),int(active))
            if ident in entries and entries[ident]!=row:
                raise ValueError('Conflicting reward transaction')
            entries[ident]=row
        page=conn['pageInfo']
        if not page['hasNextPage']:
            break
        cursor=page['endCursor']
        if not cursor or cursor in seen or len(seen)>=50:
            raise ValueError('Invalid reward pagination')
        seen.add(cursor)
    return list(entries.values())


def save(db,rows):
    accounting.initialize(db)
    db.executemany('INSERT OR REPLACE INTO kraken_reward_credits VALUES (?,?,?,?)',rows)


def merge(manual,transactions):
    """Compare multiplicity of equal dated amounts; don't add manual + API twice."""
    by_manual=defaultdict(Counter)
    by_provider=defaultdict(Counter)
    for day,kind,gbp in manual:
        by_manual[day][Decimal(str(gbp))*100]+=1
    for day,pence in transactions:
        by_provider[day][pence]+=1
    lines=[]
    conflicts=[]
    for day in sorted(set(by_manual)|set(by_provider)):
        a,b=by_manual[day],by_provider[day]
        if a and b and a-b:
            # No proof that differently-valued rows are separate. Retain only the
            # documented statement rows for this date until reconciled.
            conflicts.append(dict(day=day,statementGbp=float(sum(k*v for k,v in a.items())/100),
                                  apiGbp=float(sum(k*v for k,v in b.items())/100)))
            merged=a
        else:
            merged=a|b
        for pence,count in sorted(merged.items()):
            lines.extend(dict(day=day,kind='charge-pack',gbp=float(pence/100)) for _ in range(count))
    return lines,conflicts
