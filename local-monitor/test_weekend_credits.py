import sqlite3
import unittest

import accounting
import financial_adapter
import kraken_rewards


class WeekendCredits(unittest.TestCase):
    def test_two_equal_credits_repeat_sync_and_reversal(self):
        db=sqlite3.connect(':memory:')
        self.addCleanup(db.close)
        def credit(key, **changes):
            item=dict(id=key,postedDate='2026-11-09',title='Weekend Happy Hour',
                      amount=1,isIssued=True,isReversed=False,isHeld=False)
            item['__typename']='Credit'
            return dict(item,**changes)
        items=[credit('a'),credit('b',isIssued=False),credit('a'),credit('c',isHeld=True),
               credit('d',title='Weekend Happy Hour estimate')]
        def request(*args):
            return dict(account=dict(transactions=dict(edges=[dict(node=i) for i in items],
                                                       pageInfo=dict(hasNextPage=False))))
        def sync():
            rows=kraken_rewards.read_transactions(request,'token','account','2026-10-05')
            kraken_rewards.save(db,rows,snapshot=True)
            history=accounting.read(db)
            return financial_adapter.report(history,1800000000)['lifetime']
        sync()
        result=sync()
        self.assertEqual(result['weekendHappyHourCreditGbp'],.02)
        self.assertEqual(result['accountCreditGbp'],.02)
        self.assertFalse(result['chargePackCreditGbp'])
        items[1]['isReversed']=True
        self.assertEqual(sync()['accountCreditGbp'],.01)
