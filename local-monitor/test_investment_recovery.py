from datetime import date, timedelta
import sqlite3
import unittest

import accounting
import financial_adapter as finance
import investment_recovery as recovery


class RecoveryTests(unittest.TestCase):
    def setUp(self):
        self.day=date(2026,11,3)
        self.start=finance.civil_start(self.day)
        self.rates={(str(self.day),'Standard'):.2219,(str(self.day),'Low'):.033}

    def slot(self,c=0,d=0,pv=0,load=0,imp=0,exp=0,ev=0,low=None,price=12,rates=None,seconds=1800):
        t=self.start
        row=lambda v:dict(start=t*1000,end=(t+1800)*1000,value=v)
        sample=lambda v:[v,seconds] if v is not None else None
        home=imp-ev
        low=home if low is None else low
        return recovery.slot_value(t,sample(c),sample(d),sample(pv),sample(load),row(imp),row(exp),
                                   dict(end=(t+1800)*1000,pence=price),
                                   dict(end=(t+1800)*1000,homeLowKwh=low,homeStandardKwh=home-low,
                                        homeLowGbp=low*.033,homeStandardGbp=(home-low)*.2219,
                                        evLowKwh=ev,evStandardKwh=0),
                                   self.rates if rates is None else rates)

    def test_bens_example_and_losses(self):
        charged=self.slot(c=5,imp=5)
        delivered=self.slot(d=5,load=5)
        self.assertAlmostEqual(charged['gridChargeCostGbp'],.165)
        self.assertAlmostEqual(delivered['batteryHouseGrossGbp'],1.1095)
        self.assertAlmostEqual(charged['recoveryGbp']+delivered['recoveryGbp'],.9445)
        lossy=self.slot(c=5.5,imp=5.5)
        self.assertAlmostEqual(lossy['recoveryGbp']+delivered['recoveryGbp'],.928)

    def test_export_once_and_solar_house(self):
        r=self.slot(d=3,pv=2,load=2,exp=3)
        self.assertAlmostEqual(r['exportGbp'],.36)
        self.assertAlmostEqual(r['batteryExportGbp'],.36)
        self.assertAlmostEqual(r['solarHouseGrossGbp'],.4438)
        self.assertAlmostEqual(r['recoveryGbp'],.8038)
        r=self.slot(d=1,pv=3,load=1,exp=3)
        self.assertAlmostEqual(r['batteryExportGbp']+r['otherExportGbp'],.36)
        self.assertAlmostEqual(r['recoveryGbp'],.36+.2219)
        self.assertAlmostEqual(self.slot(pv=1,exp=1,price=-10)['recoveryGbp'],-.1)

    def test_ev_and_missing(self):
        r=self.slot(d=2,load=3,imp=1,ev=1)
        self.assertEqual(r['batteryHouseGrossGbp'],0)
        self.assertEqual(r['solarHouseGrossGbp'],0)
        r=self.slot(c=1,imp=2,ev=1,load=1)
        self.assertAlmostEqual(r['gridChargeCostGbp'],.033)
        self.assertIsNone(self.slot(d=1,load=1,rates={}))
        self.assertIsNone(self.slot(d=1,load=1,seconds=1600))
        r=self.slot(d=1,load=2,pv=0)
        self.assertFalse(r['solarKnown'])
        self.assertAlmostEqual(r['batteryHouseGrossGbp'],.2219)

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
            hist=dict(streams={'gridImport':[row(1)],'gridExport':[row(0)]},
                      tariffs={'export':[dict(start=t*1000,end=(t+1800)*1000,pence=12)]},
                      supplierEstimates=[est])
            out=recovery.report(db,hist,finance.boundary(self.day))
            self.assertEqual(before,db.total_changes)
            day=out['days'][-1]
            self.assertEqual(day['day'],str(self.day))
            self.assertEqual(day['matchedIntervals'],1)
            self.assertFalse(day['complete'])
            self.assertAlmostEqual(day['recoveryGbp'],.2219)
            self.assertAlmostEqual(out['lifetime']['recoveryGbp'],.2219)
            self.assertAlmostEqual(out['months'][0]['recoveryGbp'],.2219)
            self.assertIsNone(out['days'][0]['recoveryGbp'])
            self.assertFalse(out['verifiedEvExclusion'])
            self.assertIsNone(out['forecast'])


if __name__=='__main__':
    unittest.main()
