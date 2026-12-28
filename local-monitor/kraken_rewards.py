"""Read-only posted Octopus account credits, with statement issuance retained as provenance.

Recognise only explicit Charge Pack rewards, Weekend Happy Hour and redeemed points. Reversed or
held entries never count. A posted credit need not be issued on a billing
document to affect the account balance. Reconcile by category/date/amount.
"""
from collections import Counter, defaultdict
from datetime import date
from decimal import Decimal
import accounting

TITLES={'weekend happy hour':'weekend-happy-hour','charge pack reward':'charge-pack','points redeemed for account credit':'octopoints'}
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
            # isIssued refers to a billing document, not application to the account.
            # Keep the on-disk pending status for compatibility: it means unbilled.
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
        # A successful full history fetch supersedes previously unbilled entries.
        # If an unbilled credit disappears, stop counting it until returned.
        db.execute("UPDATE kraken_account_credits SET status='withdrawn' WHERE status='pending'")
    db.executemany('INSERT OR REPLACE INTO kraken_account_credits VALUES (?,?,?,?,?)',converted)


def merge(manual,transactions):
    """Return posted credits, legacy empty pending list, and reconciliation conflicts.

    Both issued and unbilled (legacy pending) account credits are posted facts.
    Match statement evidence by multiplicity so two equal credits can both count,
    but billing-document issuance never creates a second credit.
    """
    by_manual=defaultdict(Counter)
    posted=defaultdict(Counter)
    excluded=defaultdict(Counter)
    for day,kind,gbp in manual:
        by_manual[(day,kind)][Decimal(str(gbp))*100]+=1
    for day,kind,pence,status in transactions:
        if status in ('issued','pending'):
            posted[(day,kind)][pence]+=1
        elif status=='excluded':
            excluded[(day,kind)][pence]+=1
    confirmed_lines=[]
    conflicts=[]
    for day,kind in sorted(set(by_manual)|set(posted)):
        a,b=by_manual[(day,kind)],posted[(day,kind)]
        # Suppress stale statement evidence matching an explicitly reversed or
        # held transaction, after matching any still-valid equal credits.
        a=a-((a-b)&excluded[(day,kind)])
        if a and b and a-b:
            conflicts.append(dict(day=day,kind=kind,statementGbp=float(sum(k*v for k,v in a.items())/100),
                                  apiGbp=float(sum(k*v for k,v in b.items())/100)))
            confirmed=a
        else:
            confirmed=a|b
        for pence,count in sorted(confirmed.items()):
            confirmed_lines.extend(dict(day=day,kind=kind,gbp=float(pence/100)) for _ in range(count))
    # Retain the API shape for older dashboard clients; no posted rewards are
    # "pending" solely because they have not appeared on a bill.
    return confirmed_lines,[],conflicts
