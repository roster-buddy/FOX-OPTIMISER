from datetime import date
import json
import sqlite3
import unittest

import accounting
import battery_demo as demo
import financial_adapter as finance


def estimate(t, home_low=1, home_standard=0, ev=0):
    return dict(start=t*1000, end=(t+1800)*1000, homeLowKwh=home_low,
                homeLowGbp=home_low*.07, homeStandardKwh=home_standard,
                homeStandardGbp=home_standard*.24, evLowKwh=ev, evStandardKwh=0)


class DemoTests(unittest.TestCase):
    def setUp(self):
        self.start=finance.civil_start(date(2026,11,2))

    def slot(self, c, d, i, x, est=None, rate=12, seconds=1800, weights=None):
        t=self.start
        row=lambda v: dict(start=t*1000,end=(t+1800)*1000,value=v)
        return demo.slot_value(t,[c,seconds],[d,seconds],row(i),row(x),
                               dict(end=(t+1800)*1000,pence=rate),est or estimate(t,i),weights or {})

    def test_cost_and_benefit_do_not_double_count(self):
        r,why=self.slot(2,3,1.5,1,rate=30)
        self.assertIsNone(why)
        self.assertAlmostEqual(r['gridChargeCostGbp'],.105)
        self.assertAlmostEqual(r['solarOpportunityGbp'],.15)
        self.assertAlmostEqual(r['houseAvoidedGbp'],.14)
        self.assertAlmostEqual(r['attributedExportGbp'],.30)
        self.assertAlmostEqual(r['exportUpliftGbp'],.18)
        self.assertAlmostEqual(r['netGbp'],.185)
        self.assertAlmostEqual(r['netWithoutHouseGbp'],.045)

    def test_ev_billed_slot_never_credited_as_house(self):
        r,_=self.slot(1,2,1,0,estimate(self.start,0,ev=1))
        self.assertEqual(r['evExcludedKwh'],2)
        self.assertEqual(r['assumedHouseKwh'],0)
        self.assertEqual(r['houseAvoidedGbp'],0)
        self.assertEqual(r['gridChargeKwh'], 0)
        self.assertAlmostEqual(r['netGbp'], -.12)

    def test_mixed_import_only_home_can_charge_battery(self):
        r, reason = self.slot(1, 0, 3, 0, estimate(self.start, .25, ev=2.75))
        self.assertIsNone(reason)
        self.assertAlmostEqual(r['gridChargeCostGbp'], .25 * .07)
        self.assertAlmostEqual(r['solarOpportunityGbp'], .75 * .12)

    def test_reject_mismatched_or_invalid_supplier_split(self):
        for est in (estimate(self.start, .5, ev=1), estimate(self.start, 2, ev=-1),
                    estimate(self.start, float('nan'))):
            r, reason = self.slot(1, 0, 1, 0, est)
            self.assertIsNone(r)
            self.assertEqual(reason, 'import_mismatch')

    def test_missing_price_or_coverage_is_not_zero(self):
        r,reason=self.slot(0,1,0,0,estimate(self.start,0,0))
        self.assertIsNone(r); self.assertEqual(reason,'home_rate_missing')
        r,reason=self.slot(0,1,0,0,seconds=1700)
        self.assertIsNone(r); self.assertEqual(reason,'sample_gap')
        r,reason=self.slot(0,1,0,0,estimate(self.start,0,0),weights={('2026-11-02','Low'):.07})
        self.assertAlmostEqual(r['netGbp'],.07)
        self.assertTrue(r['assumedRate'])

    def test_negative_prices_preserved_and_export_capped(self):
        r,_=self.slot(0,1,0,3,rate=-10)
        self.assertEqual(r['attributedExportKwh'],1)
        self.assertAlmostEqual(r['netGbp'],-.10)
        self.assertAlmostEqual(r['exportUpliftGbp'],-.22)

    def test_daytime_house_avoidance_ignores_unconfirmed_low_rate(self):
        self.start+=12*3600
        r,why=self.slot(1,2,1,0,estimate(self.start),weights={('2026-11-02','Standard'):.24,('2026-11-02','Low'):.07})
        self.assertIsNone(why)
        self.assertAlmostEqual(r['houseAvoidedGbp'],.48)
        self.assertAlmostEqual(r['gridChargeCostGbp'],.07)
        self.assertTrue(r['assumedRate'])

    def test_database_history_stays_unchanged_and_match_absolute_time(self):
        t=self.start
        day='2026-11-02'
        with sqlite3.connect(':memory:') as db:
            accounting.initialize(db)
            db.execute('INSERT INTO foxcloud_sample_days VALUES (?,?,?)',(day,json.dumps({}),t))
            for metric,power in [('charge',0),('discharge',2)]:
                db.executemany('INSERT INTO foxcloud_samples VALUES (?,?,?,?,?)',
                               [(s,metric,power,'offset',t) for s in range(t,t+3601,300)])
            before=db.total_changes
            hist=dict(foxcloudSampleDays=[dict(day=day)],supplierEstimates=[estimate(t),estimate(t+1800)],
                      streams={'gridImport':[dict(start=s*1000,end=(s+1800)*1000,value=1) for s in (t,t+1800)],
                               'gridExport':[dict(start=s*1000,end=(s+1800)*1000,value=.5) for s in (t,t+1800)]},
                      tariffs={'export':[dict(start=s*1000,end=(s+1800)*1000,pence=p) for s,p in ((t,12),(t+1800,30))]})
            r=demo.report(db,hist)
            self.assertEqual(before,db.total_changes)
            self.assertEqual(r['lifetime']['matchedIntervals'],2)
            self.assertEqual(r['lifetime']['expectedIntervals'],48)
            self.assertEqual(r['lifetime']['completeDays'],0)
            self.assertAlmostEqual(r['lifetime']['attributedExportGbp'],.21)
            self.assertIsNone(r['verifiedSavingsGbp'])
            self.assertIsNone(r['forecast'])
            self.assertFalse(r['verifiedEvExclusion'])
            hist['tariffs']['export']=[]
            blank=demo.report(db,hist)
            self.assertIsNone(blank['lifetime']['netGbp'])
            self.assertEqual(blank['lifetime']['matchedIntervals'],0)


if __name__=='__main__':
    unittest.main()
