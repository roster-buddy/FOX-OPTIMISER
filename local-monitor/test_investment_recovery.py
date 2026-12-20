from datetime import date, datetime, timezone, timedelta
import json
import sqlite3
import unittest

import accounting
import financial_adapter as finance
import investment_recovery as recovery


class RecoveryTests(unittest.TestCase):
    def setUp(self):
        self.day=date(2026,11,3)
        self.start=finance.civil_start(self.day)+12*3600
        self.rates={(str(self.day),'Standard'):.2219,(str(self.day),'Low'):.033}

    def slot(self,c=0,d=0,pv=0,load=0,imp=0,exp=0,ev=0,low=None,price=12,rates=None,seconds=1800,ev_observed=False):
        t=self.start
        row=lambda v:dict(start=t*1000,end=(t+1800)*1000,value=v)
        sample=lambda v:[v,seconds] if v is not None else None
        home=imp-ev
        low=0 if low is None else low
        return recovery.slot_value(t,sample(c),sample(d),sample(pv),sample(load),row(imp),row(exp),
                                   dict(end=(t+1800)*1000,pence=price),
                                   dict(end=(t+1800)*1000,homeLowKwh=low,homeStandardKwh=home-low,
                                        homeLowGbp=low*.033,homeStandardGbp=(home-low)*.2219,
                                        evLowKwh=ev,evStandardKwh=0),
                                   self.rates if rates is None else rates, ev_observed)

    def test_bens_example_and_losses(self):
        charged=self.slot(c=5,imp=5,low=5)
        delivered=self.slot(d=5,load=5.2,imp=.2)
        self.assertAlmostEqual(charged['gridChargeCostGbp'],.165)
        self.assertAlmostEqual(delivered['batteryHouseGrossGbp'],1.1095)
        self.assertAlmostEqual(charged['recoveryGbp']+delivered['recoveryGbp'],.9445)
        lossy=self.slot(c=5.5,imp=5.5,low=5.5)
        self.assertAlmostEqual(lossy['recoveryGbp']+delivered['recoveryGbp'],.928)

    def test_export_once_and_solar_house(self):
        r=self.slot(d=3,pv=2,load=2,exp=3)
        self.assertAlmostEqual(r['exportGbp'],.36)
        self.assertAlmostEqual(r['batteryExportGbp'],.36)
        self.assertAlmostEqual(r['solarHouseGrossGbp'],.066)
        self.assertAlmostEqual(r['recoveryGbp'],.36)
        r=self.slot(d=1,pv=3,load=1,exp=3)
        self.assertAlmostEqual(r['batteryExportGbp']+r['otherExportGbp'],.36)
        self.assertAlmostEqual(r['recoveryGbp'],.36)
        self.assertAlmostEqual(self.slot(pv=1,exp=1,price=-10)['recoveryGbp'],-.1)

    def test_ev_and_missing(self):
        r=self.slot(d=2,load=3,imp=1,ev=1)
        self.assertEqual(r['batteryHouseGrossGbp'],0)
        self.assertEqual(r['solarHouseGrossGbp'],0)
        r=self.slot(c=1,imp=2,ev=1,load=1,low=1)
        self.assertAlmostEqual(r['gridChargeCostGbp'],.033)
        self.assertTrue(self.slot(d=1,load=1,rates={})['rateMissing'])
        self.assertIsNone(self.slot(d=1,load=1,seconds=1600))
        r=self.slot(d=1,load=2,pv=0)
        self.assertFalse(r['solarKnown'])
        self.assertAlmostEqual(r['batteryHouseGrossGbp'],.033)
        self.assertTrue(r['rateUncertain'])

    def test_smart_house_tariff_and_observed_ev(self):
        r=self.slot(d=5,load=5.2,imp=.2,low=.2)
        self.assertAlmostEqual(r['batteryHouseGrossGbp'],.165)
        self.assertFalse(r['rateUncertain'])
        r=self.slot(d=5,load=5.2,imp=.2,low=.2,ev_observed=True)
        self.assertEqual(r['batteryHouseGrossGbp'],0)
        self.assertTrue(r['evObserved'])

    def test_historical_ohme_positive_evidence(self):
        t=self.start
        with sqlite3.connect(':memory:') as db:
            db.execute('CREATE TABLE snapshots (time REAL PRIMARY KEY, payload TEXT)')
            for when, age, power, unit in [(t,0,7000,'W'),(t+1800,1500,7,'kW'),(t+3600,0,0,'kW'),(t+5400,0,7,'unknown')]:
                stamp=datetime.fromtimestamp(when-age,timezone.utc).isoformat()
                row=dict(connected=True,readings={'ev_power':dict(value=power,unit=unit,last_reported=stamp)})
                db.execute('INSERT INTO snapshots VALUES (?,?)',(when,json.dumps(row)))
            self.assertEqual(recovery.observed_ev_slots(db),{t})

    def test_history_shared_dates_partial_read_only(self):
        t=self.start
        with sqlite3.connect(':memory:') as db:
            accounting.initialize(db)
            for metric,power in [('charge',0),('discharge',2),('pv',0),('load',2)]:
                db.executemany('INSERT INTO foxcloud_samples VALUES (?,?,?,?,?)',
                               [(s,metric,power,'offset',t) for s in range(t,t+1801,300)])
            before=db.total_changes
            row=lambda v:dict(start=t*1000,end=(t+1800)*1000,value=v)
            est=dict(start=t*1000,end=(t+1800)*1000,homeLowKwh=0,homeStandardKwh=1,
                     homeLowGbp=0,homeStandardGbp=.2219,evLowKwh=0,evStandardKwh=0)
            # 1 kWh grid import and 1 kWh battery, no export.
            db.execute("UPDATE foxcloud_samples SET value=4 WHERE metric='load'")
            before=db.total_changes
            hist=dict(streams={'gridImport':[row(1)],'gridExport':[row(0),dict(start=(t+1800)*1000,end=(t+3600)*1000,value=.5)]},
                      tariffs={'export':[dict(start=t*1000,end=(t+1800)*1000,pence=12),dict(start=(t+1800)*1000,end=(t+3600)*1000,pence=12)]},
                      supplierEstimates=[est])
            out=recovery.report(db,hist,finance.boundary(self.day))
            self.assertEqual(before,db.total_changes)
            day=out['days'][-1]
            self.assertEqual(day['day'],str(self.day))
            self.assertEqual(day['matchedIntervals'],1)
            self.assertEqual(day['exportIntervals'],2)
            self.assertEqual(day['foxIntervals'],1)
            self.assertEqual(day['meterImportIntervals'],1)
            self.assertEqual(day['meterExportIntervals'],2)
            self.assertEqual(day['supplierIntervals'],1)
            self.assertFalse(day['complete'])
            self.assertAlmostEqual(day['recoveryGbp'],.2819)
            self.assertAlmostEqual(out['lifetime']['recoveryGbp'],.2819)
            self.assertAlmostEqual(out['months'][0]['recoveryGbp'],.2819)
            self.assertIsNone(out['days'][0]['recoveryGbp'])
            self.assertFalse(out['verifiedEvExclusion'])
            self.assertIsNone(out['forecast'])

    def test_recorded_rewards_deduplicated_even_on_missing_energy_days(self):
        day=str(self.day)
        prior=str(self.day-timedelta(days=1))
        with sqlite3.connect(':memory:') as db:
            accounting.initialize(db)
            db.execute('INSERT INTO bill_credits VALUES (?,?,?,?)',('manual',day,'charge-pack',1.25))
            db.executemany('INSERT INTO kraken_reward_credits VALUES (?,?,?,?)',[
                ('duplicate',day,125,1),('additional',day,75,1),
                ('earlier',prior,50,1),('reversed',day,99,0),
                ('future',str(self.day+timedelta(days=1)),100,1),
                ('before-installation','2026-10-04',100,1)])
            out=recovery.report(db,accounting.read(db),finance.boundary(self.day))
            self.assertEqual(out['lifetime']['chargePackRewardGbp'],2.50)
            self.assertEqual(out['lifetime']['recoveryGbp'],2.50)
            self.assertEqual(out['lifetime']['rewardDays'],2)
            self.assertEqual(out['lifetime']['rewardCount'],3)
            self.assertEqual(out['lifetime']['matchedDays'],0)
            self.assertEqual(out['days'][-1]['recoveryGbp'],2)
            self.assertFalse(out['days'][-1]['complete'])
            self.assertEqual(out['days'][-1]['rewardCount'],2)
            self.assertEqual(out['months'][0]['recoveryGbp'],2.50)


if __name__=='__main__':
    unittest.main()
