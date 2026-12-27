import sqlite3
import unittest
from datetime import datetime
import price_tail as p
from export_demo import allocate,simulate


class TailTests(unittest.TestCase):
    def test_preview_and_refresh(self):
        now=datetime(2026,12,28,16,tzinfo=p.UK)
        day=now.date()
        times=p.daytime(day)
        rows={t:dict(start=t,loadKwh=.1,solarKwh=0) for t in p.slots(day)}
        plan=simulate(rows.values(),1)
        prices=dict.fromkeys(times[:-1],12)
        self.assertEqual(allocate(plan,rows,prices,[],3.3)['status'],'pending')
        r=allocate(plan,rows,prices,[],3.3,True)
        self.assertTrue(r['sales'])
        self.assertNotIn(times[-1],[x['start'] for x in r['sales']])
        db=sqlite3.connect(':memory:')
        frozen=dict(agilePrices={str(t):v for t,v in prices.items()})
        p.refresh_today(db,now,'E',lambda t,r:prices)
        self.assertEqual(len(p.current(db,day,frozen)),35)
        prices[times[-1]]=-2
        p.refresh_today(db,now,'E',lambda t,r:prices)
        self.assertEqual(p.current(db,day,frozen)[str(times[-1])],-2)
        self.assertEqual(len(frozen['agilePrices']),35)
        del prices[times[0]]
        self.assertEqual(allocate(plan,rows,prices,[],3.3,True)['status'],'pending')
        db.close()
