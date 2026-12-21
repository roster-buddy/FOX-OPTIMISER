"""Read-only posted Octopus account credits, with separate issued/pending states.

Recognise only explicit Charge Pack rewards and redeemed points. Reversed or
held entries never count. Reconcile statement evidence by category/date/amount.
"""
from collections import Counter, defaultdict
from datetime import date
from decimal import Decimal
import accounting

TITLES={'charge pack reward':'charge-pack','points redeemed for account credit':'octopoints'}
QUERY='''query($account:String!,$cursor:String){
 account(accountNumber:$account){transactions(first:100,after:$cursor){
 edges{node{__typename ... on Credit{id postedDate title amount isIssued isReversed isHeld}}}
 pageInfo{hasNextPage endCursor}
 }}}
'''


def read_transactions(request,token,account,earliest):
    cursor=None
    seen=set()
    entries={}
    while True:
        data=request(QUERY,dict(account=account,cursor=cursor),token)
        conn=data['account']['transactions']
        for edge in conn['edges']:
            item=edge['node']
            title=item.get('title')
            kind=TITLES.get(title.strip().casefold()) if isinstance(title,str) else None
            if item.get('__typename')!='Credit' or kind is None:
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
            status='excluded' if item['isReversed'] or item['isHeld'] else 'issued' if item['isIssued'] else 'pending'
            row=(ident,day,kind,abs(value),status)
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


def save(db,rows,*,snapshot=False):
    accounting.initialize(db)
    # Preserve the legacy table for safe upgrades. A new record supersedes any
    # legacy row with the same provider ID, including a reversal or held status.
    converted=[(r[0],r[1],'charge-pack',r[2],'issued' if r[3] else 'excluded')
               if len(r)==4 else r for r in rows]
    if snapshot:
        # A successful full history fetch supersedes previously provisional entries.
        # If a pending credit disappears, stop counting it until it is returned.
        db.execute("UPDATE kraken_account_credits SET status='excluded' WHERE status='pending'")
    db.executemany('INSERT OR REPLACE INTO kraken_account_credits VALUES (?,?,?,?,?)',converted)


def merge(manual,transactions):
    """Return issued, pending and conflicts. Statement evidence counts once."""
    by_manual=defaultdict(Counter)
    issued=defaultdict(Counter)
    pending=defaultdict(Counter)
    for day,kind,gbp in manual:
        by_manual[(day,kind)][Decimal(str(gbp))*100]+=1
    for day,kind,pence,status in transactions:
        if status=='issued':
            issued[(day,kind)][pence]+=1
        elif status=='pending':
            pending[(day,kind)][pence]+=1
    confirmed_lines=[]
    pending_lines=[]
    conflicts=[]
    for day,kind in sorted(set(by_manual)|set(issued)|set(pending)):
        a,b,c=by_manual[(day,kind)],issued[(day,kind)],pending[(day,kind)]
        if a and (b or c) and a-(b+c):
            conflicts.append(dict(day=day,kind=kind,statementGbp=float(sum(k*v for k,v in a.items())/100),
                                  apiGbp=float(sum(k*v for k,v in (b+c).items())/100)))
            confirmed,unissued=a,Counter()
        else:
            confirmed=a|b
            # A documented statement line can finalise a matching pending credit.
            unissued=c-(a-b)
        for target,values in ((confirmed_lines,confirmed),(pending_lines,unissued)):
            for pence,count in sorted(values.items()):
                target.extend(dict(day=day,kind=kind,gbp=float(pence/100)) for _ in range(count))
    return confirmed_lines,pending_lines,conflicts
