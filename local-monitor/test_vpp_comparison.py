import json
import sqlite3
import unittest
from datetime import date, datetime

import vpp_comparison as v


class CompareTests(unittest.TestCase):
    def setUp(self):
        self.day = date(2026,12,27)
        self.times = v.window(self.day)
        self.plan = dict(day=str(self.day),importP=3.3,fixedP=12,blocked=[],
                         agilePrices={str(t):15 for t in self.times},
                         household=dict(trajectory=[dict(start=self.times[12])]),
                         fixed=dict(status='modelled',targetPct=100,sales=[]),
                         agile=dict(status='modelled',targetPct=100,sales=[]))
        self.rows = [dict(t=t,net=0,homeCost=0,revenue=0,price=.033,ev=False) for t in self.times]

    def test_immutable_stages_and_cutoff(self):
        store = sqlite3.connect(':memory:')
        self.addCleanup(store.close)
        for h,m in [(18,0),(19,2),(22,3),(23,1),(23,15),(23,30)]:
            now = datetime(2026,12,26,h,m,tzinfo=v.UK)
            self.plan.update(issued=now.isoformat(),minute=m)
            v.freeze(store,self.plan,now)
        saved = dict(store.execute('SELECT stage,plan FROM strategy_history'))
        self.assertEqual(set(saved),{'initial','revised','final'})
        self.assertEqual(json.loads(saved['final'])['minute'],1)

    def test_credit_and_energy_neutrality(self):
        r = v.replay(self.rows,5,5,self.plan,'fixed',.5)
        self.assertAlmostEqual(r['closingKwh'],10)
        self.assertAlmostEqual(r['deltaBeforeCreditsGbp'],0)
        self.assertAlmostEqual(r['deltaAfterPostedPackGbp'],-.5)

    def test_ev_and_floor(self):
        self.plan['fixed']['sales']=[dict(start=t,kwh=2) for t in self.times]
        self.rows[-1]['ev']=True
        r = v.replay(self.rows,10,5,self.plan,'fixed',0)
        self.assertAlmostEqual(r['at19Kwh'],2)
        self.assertAlmostEqual(r['closingKwh'],.5)
        self.assertAlmostEqual(r['exportKwh'],9.5*.95)
        for row in self.rows:
            row['ev']=True
        self.assertEqual(v.replay(self.rows,10,5,self.plan,'fixed',0)['exportKwh'],0)

    def test_missing_agile_prices(self):
        self.plan['agilePrices'].clear()
        with self.assertRaises(v.Pending):
            v.replay(self.rows,5,5,self.plan,'agile',0)
        self.assertEqual(len(v.window(date(2026,10,25))),50)
        self.assertEqual(len(v.window(date(2026,3,29))),46)

    def test_end_to_end_meter_gap(self):
        db = sqlite3.connect(':memory:')
        self.addCleanup(db.close)
        v.accounting.initialize(db)
        db.executemany('INSERT INTO foxcloud_samples VALUES (?,?,?,?,?)',
            [(t,m,x,'test',t) for t in range(self.times.start,self.times.stop+1,300)
             for m,x in [('load',.4),('charge',0),('discharge',0),('soc',100)]])
        hist = dict(streams=dict(gridImport=[],gridExport=[]),supplierEstimates=[],
                    tariffs=dict(export=[]),billCredits=[])
        for t in self.times:
            row = dict(start=t*1000,end=(t+1800)*1000)
            hist['streams']['gridImport'].append(dict(row,value=.2))
            hist['streams']['gridExport'].append(dict(row,value=0))
            hist['supplierEstimates'].append(dict(row,homeStandardKwh=.2,homeStandardGbp=.04,
                homeLowKwh=0,homeLowGbp=0,evLowKwh=0,evStandardKwh=0))
        evidence = (set(),set(),set())
        r = v.score(db,hist,self.plan,evidence)
        self.assertAlmostEqual(r['supplierHomeGbp'],1.92)
        self.assertAlmostEqual(r['fixed']['estimatedHomeCost'],.48)
        hist['streams']['gridExport'].pop()
        with self.assertRaises(v.Pending):
            v.score(db,hist,self.plan,evidence)
