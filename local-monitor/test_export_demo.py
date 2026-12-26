import unittest
from datetime import date
from unittest.mock import patch
import io
import export_demo as e
from solar_report import slots


class ExportTests(unittest.TestCase):
    def setUp(self):
        self.rows = {t:dict(start=t,loadKwh=.1,solarKwh=0) for t in slots(date(2026,12,27))}
        self.plan = e.simulate(self.rows.values(),1)
        self.ts = [x['start'] for x in self.plan['trajectory']]
        self.prices = dict.fromkeys(self.ts,12)

    def run_plan(self, blocked=()):
        return e.allocate(self.plan,self.rows,self.prices,blocked,3.3)

    def test_fixed(self):
        r = self.run_plan()
        self.assertAlmostEqual(r['targetPct'],100)
        self.assertAlmostEqual(r['marginGbp'],r['exportKwh']*(.12-.033/.95**2))
        self.assertTrue(all(s['kwh'] <= 1.75 for s in r['sales']))

    def test_expensive_and_ev(self):
        self.prices = dict.fromkeys(self.ts,-1)
        self.prices[self.ts[1]]=30
        self.prices[self.ts[3]]=3.4
        self.assertEqual(self.run_plan()['exportKwh'],1.75)
        blocked=e.blocked_times(self.ts,'06:10-06:20,22:45-05:40')
        self.assertEqual(len(blocked),4)
        self.assertEqual(self.run_plan(blocked)['exportKwh'],0)
        del self.prices[self.ts[0]]
        self.assertEqual(self.run_plan()['status'],'pending')

    def test_solar_headroom(self):
        self.rows[self.ts[2]]['solarKwh']=3
        self.plan=e.simulate(self.rows.values(),1)
        self.prices=dict.fromkeys(self.ts,0)
        self.prices[self.ts[2]]=50
        self.prices[self.ts[-1]]=20
        r=self.run_plan()
        self.assertEqual(len(r['sales']),1)
        self.assertLessEqual(r['exportKwh']/.95+max(x['socPct'] for x in self.plan['trajectory'])/10,10)

    def test_api_utc(self):
        response=io.BytesIO(b'{"results":[{"valid_from":"2026-12-27T05:30:00Z","valid_to":"2026-12-27T06:00:00Z","value_inc_vat":-2}]}')
        with patch.object(e,'urlopen',return_value=response):
            self.assertEqual(e.agile_prices(self.ts,'E'),{self.ts[0]:-2})
