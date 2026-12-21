import json
import sqlite3
import unittest
from datetime import date, datetime, timezone, timedelta

import accounting
import financial_adapter as finance
import household_learning as h


def row(t, **kwargs):
    return dict(start=t*1000,end=(t+1800)*1000,**kwargs)


def estimate(t,home=0.1,ev=0):
    return row(t,homeLowKwh=home,homeStandardKwh=0,evLowKwh=ev,evStandardKwh=0)


class HouseholdLearningTest(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(':memory:')
        accounting.initialize(self.db)
        self.db.execute('CREATE TABLE snapshots (time REAL PRIMARY KEY,payload TEXT NOT NULL)')
        self.now = finance.civil_start(date(2026,12,21))
        self.t = finance.civil_start(date(2026,12,14))
        self.w = {key:{self.t:[value,1800]} for key,value in zip(h.METRICS,[.3,0,.1,-.1])}
        self.history = {'streams':{'gridImport':[],'gridExport':[]},'supplierEstimates':[]}

    def sample(self, **kwargs):
        args=dict(slot=self.t,windows=self.w,incoming=row(self.t,value=.1),outgoing=row(self.t,value=0),estimate=estimate(self.t),ev_active=False)
        args.update(kwargs)
        return h.household_sample(**args)

    def test_sample_gates(self):
        self.assertEqual(self.sample(),(.3,None))
        self.assertEqual(self.sample(ev_active=True),(None,'evObserved'))
        self.assertEqual(self.sample(estimate=estimate(self.t,0,.1)),(None,'evBilled'))
        self.assertEqual(self.sample(estimate=estimate(self.t,.2)),(None,'unreconciledSupplier'))
        self.assertEqual(self.sample(estimate=None),(None,'missingMeterOrSupplier'))
        self.assertEqual(self.sample(estimate=estimate(self.t+1)),(None,'missingMeterOrSupplier'))
        self.w['meter2'].clear()
        self.assertEqual(self.sample(),(None,'unknownSolar'))
        self.w['meter2'][self.t]=[.1,1800]
        self.assertEqual(self.sample(),(None,'unknownSolar'))
        self.w['meter2'][self.t]=[-.1,1800]
        self.w['load'][self.t]=[1,1800]
        self.assertEqual(self.sample(),(None,'unbalancedEnergy'))
        self.w['load'][self.t]=[.3,1500]
        self.assertEqual(self.sample(),(None,'missingFox'))

    def add_snapshot(self,t,unplugged=True,fresh=True):
        stamp=datetime.fromtimestamp(t-(0 if fresh else 1300),timezone.utc).isoformat()
        payload={'connected':True,'readings':{
            'ev_status':{'value':'unplugged' if unplugged else 'charging','last_reported':stamp},
            'ev_power':{'value':0 if unplugged else 7,'unit':'kW','last_reported':stamp}}}
        self.db.execute('INSERT OR REPLACE INTO snapshots VALUES (?,?)',(t,json.dumps(payload)))

    def test_ohme_evidence(self):
        for t in range(self.t,self.t+1800,60):
            self.add_snapshot(t)
        self.assertEqual(h.unplugged_evidence(self.db,self.t,self.t+1800),{self.t})
        self.add_snapshot(self.t+600,fresh=False)
        diagnostics={}
        self.assertEqual(h.unplugged_evidence(self.db,self.t,self.t+1800,diagnostics),set())
        self.assertEqual(diagnostics[self.t],'staleOhmeState')
        self.add_snapshot(self.t+600,unplugged=False)
        self.assertEqual(h.unplugged_evidence(self.db,self.t,self.t+1800),set())
        self.db.execute('DELETE FROM snapshots WHERE time>?',(self.t+60,))
        self.assertEqual(h.unplugged_evidence(self.db,self.t,self.t+1800),set())

    def record_slot(self,t,l):
        # Perfectly balanced load = import + discharge + solar.
        vals={'load':l*2,'charge':0,'discharge':.2,'meter2':-.2}
        for name,value in vals.items():
            self.db.executemany('INSERT INTO foxcloud_samples VALUES (?,?,?,?,?)',
                [(ts,name,value,'test',ts) for ts in range(t,t+1801,300)])
        imp=l-.2
        self.history['streams']['gridImport'].append(row(t,value=imp))
        self.history['streams']['gridExport'].append(row(t,value=0))
        self.history['supplierEstimates'].append(estimate(t,imp))

    def test_profile_is_descriptive_and_does_not_require_ohme(self):
        for i,l in enumerate([.3,.4,.5,.6,.7,.8,.9]):
            self.record_slot(self.t+i*86400,l)
        for t in range(self.t,self.t+1800,60):
            self.add_snapshot(t)
        r=h.report(self.db,self.history,self.now,(set(),set(),set()))
        self.assertEqual(r['eligibleIntervals'],7)
        self.assertEqual(r['counts']['supplierOnly'],6)
        self.assertEqual(r['ohmeUnconfirmed'],{'noSnapshots':6})
        self.assertEqual(r['counts']['ohmeCorroborated'],1)
        self.assertEqual(r['expectedIntervals'],42*48)
        self.assertAlmostEqual(r['profiles']['weekday'][0]['medianKwh'],.5)
        self.assertEqual(r['profiles']['weekday'][0]['samples'],5)
        self.assertEqual(r['profiles']['weekday'][0]['ohmeCorroborated'],1)
        self.assertIsNone(r['profiles']['weekend'][0]['medianKwh'])
        self.assertIsNone(r['profiles']['weekday'][1]['medianKwh'])
        self.assertIsNone(r['forecast'])
        self.assertFalse(r['verifiedEvExclusion'])

    def test_validation_keeps_latest_week_out_of_training(self):
        first=date(2026,11,9)
        today=date(2026,12,21)
        observations=[]
        # Five earlier weekdays establish a two-slot pattern; the flat
        # benchmark is 0.45 kWh. Holdout includes a new untrained slot.
        for n in range(5):
            d=first+timedelta(days=n)
            observations.extend([(d,'weekday',0,.1,False),(d,'weekday',1,.8,False)])
        holdout=date(2026,12,14)
        observations.extend([(holdout,'weekday',0,.2,True),
                             (holdout,'weekday',1,.7,False),
                             (holdout,'weekday',2,5,False)])
        r=h.validation(observations,first,today)
        self.assertEqual(r['trainThrough'],'2026-12-13')
        self.assertEqual(r['testFrom'],'2026-12-14')
        self.assertEqual(r['trainingIntervals'],10)
        self.assertEqual(r['expectedIntervals'],336)
        self.assertEqual(r['eligibleIntervals'],3)
        self.assertEqual(r['comparedIntervals'],2)
        self.assertEqual(r['ohmeCorroborated'],1)
        self.assertAlmostEqual(r['actualKwh'],.9)
        self.assertAlmostEqual(r['profileKwh'],.9)
        self.assertAlmostEqual(r['maeKwh'],.1)
        self.assertAlmostEqual(r['baselineMaeKwh'],.25)
        self.assertAlmostEqual(r['biasKwh'],0)
        self.assertAlmostEqual(r['absoluteErrorPercent'],100*.2/.9)
        self.assertEqual(r['completeDays'],0)
        self.assertFalse(r['days'][0]['complete'])
        self.assertEqual(r['days'][0]['eligibleIntervals'],3)
        self.assertIsNone(r['days'][1]['actualKwh'])
        self.assertIsNone(r['byKind']['weekend']['maeKwh'])
        # An extreme held-out observation must not move the trained prediction.
        changed=observations[:-3]+[(holdout,'weekday',0,10,False)]
        self.assertAlmostEqual(h.validation(changed,first,today)['profileKwh'],.1)

    def test_validation_zero_and_insufficient_data(self):
        first=date(2026,11,9)
        today=date(2026,12,21)
        held=date(2026,12,14)
        zero=[(first+timedelta(days=i),'weekday',0,0,False) for i in range(5)]
        r=h.validation(zero+[(held,'weekday',0,0,False)],first,today)
        self.assertEqual(r['maeKwh'],0)
        self.assertIsNone(r['absoluteErrorPercent'])
        empty=h.validation([(held,'weekday',0,.5,False)],first,today)
        self.assertEqual(empty['comparedIntervals'],0)
        self.assertIsNone(empty['maeKwh'])
        self.assertIsNone(empty['profileKwh'])

    def test_clock_change_and_current_day(self):
        now=finance.civil_start(date(2026,10,26))
        r=h.report(self.db,self.history,now,(set(),set(),set()))
        self.assertEqual(r['counts']['clockChange'],50)
        self.assertEqual(r['throughDay'],'2026-10-25')
        self.assertEqual(r['eligibleIntervals'],0)
        self.assertEqual(r['readySlots'],{'weekday':0,'weekend':0})


if __name__=='__main__':
    unittest.main()
