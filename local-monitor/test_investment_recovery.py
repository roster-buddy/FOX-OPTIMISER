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

    def slot(self,c=0,d=0,pv=0,load=0,imp=0,exp=0,ev=0,low=None,price=12,rates=None,seconds=1800,ev_observed=False,smart=False,maximum=False):
        t=self.start
        row=lambda v:dict(start=t*1000,end=(t+1800)*1000,value=v)
        sample=lambda v:[v,seconds] if v is not None else None
        home=imp-ev
        low=0 if low is None else low
        return recovery.slot_value(t,sample(c),sample(d),sample(pv),sample(load),row(imp),row(exp),
                                   None if price is None else dict(end=(t+1800)*1000,pence=price),
                                   dict(end=(t+1800)*1000,homeLowKwh=low,homeStandardKwh=home-low,
                                        homeLowGbp=low*.033,homeStandardGbp=(home-low)*.2219,
                                        evLowKwh=ev,evStandardKwh=0),
                                   self.rates if rates is None else rates, ev_observed, smart, maximum)

    def test_zero_meter_export_needs_no_price(self):
        for price in (None, float('nan')):
            with self.subTest(price=price):
                self.assertAlmostEqual(self.slot(d=1, load=1, price=price)['recoveryGbp'], .2219)
                self.assertAlmostEqual(self.slot(c=1, imp=1, low=1, price=price)['recoveryGbp'], -.033)
                self.assertIsNone(self.slot(d=1, exp=.1, price=price))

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
        self.assertAlmostEqual(r['solarHouseGrossGbp'],.4438)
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
        self.assertAlmostEqual(r['batteryHouseGrossGbp'],.2219)
        self.assertTrue(r['rateUncertain'])

    def test_daytime_peak_even_if_supplier_home_low_without_ohme(self):
        r=self.slot(d=4.42,load=4.42)
        self.assertAlmostEqual(r['batteryHouseGrossGbp'],.980798)
        self.assertEqual(r['batteryHousePeakKwh'],4.42)
        self.assertEqual(r['batteryHouseCheapKwh'],0)
        self.assertTrue(r['rateUncertain'])
        r=self.slot(d=5,load=5.2,imp=.2,low=.2)
        self.assertAlmostEqual(r['batteryHouseGrossGbp'],1.1095)
        self.assertTrue(r['rateUncertain'])
        # Charging price is actual supplier cost, not the avoided-price rule.
        cost=self.slot(c=5,imp=5,low=5)
        self.assertAlmostEqual(cost['gridChargeCostGbp'],.165)

    def test_smart_house_tariff_and_observed_ev(self):
        r=self.slot(d=5,load=5.2,imp=.2,low=.2,ev_observed=True,smart=True)
        self.assertTrue(r['smartCheap'])
        self.assertEqual(r['batteryHouseGrossGbp'],0)
        self.assertTrue(r['evObserved'])
        r=self.slot(d=5,load=5.2,imp=.2,low=.2,ev_observed=True,smart=True,maximum=True)
        self.assertTrue(r['peakTariff'])
        self.assertFalse(r['smartCheap'])
        self.assertEqual(r['batteryHouseGrossGbp'],0)

    def test_clock_boundaries_dst_and_missing_band(self):
        for day in (date(2026,10,17),date(2026,10,25),date(2026,11,3)):
            for local in ('05:00','05:30','23:00','23:30'):
                stamp=datetime.fromisoformat(str(day)+'T'+local+':00')
                offset=1 if day<date(2026,10,25) else 0
                t=stamp.replace(tzinfo=timezone(timedelta(hours=offset))).timestamp()
                self.assertEqual(recovery.regular_cheap(t),local in ('05:00','23:30'))
        self.start=finance.civil_start(self.day)+5*3600
        r=self.slot(d=2,load=2)
        self.assertAlmostEqual(r['batteryHouseGrossGbp'],.066)
        self.assertEqual(r['batteryHouseCheapKwh'],2)
        self.start+=1800
        r=self.slot(d=2,load=2,rates={(str(self.day),'Low'):.033})
        self.assertTrue(r['rateMissing'])
        self.assertEqual(r['batteryHouseGrossGbp'],0)

    def test_observed_smart_requires_active_fresh_explicit_mode_and_max_overrides(self):
        t=self.start
        with sqlite3.connect(':memory:') as db:
            db.execute('CREATE TABLE snapshots (time REAL PRIMARY KEY, payload TEXT)')
            def record(at,mode,power=7,mode_age=0,power_age=0,status=None):
                def reading(value,age,unit=None):
                    return dict(value=value,unit=unit,last_reported=datetime.fromtimestamp(at-age,timezone.utc).isoformat())
                readings={'ev_power':reading(power,power_age,'kW'),'ev_charge_mode':reading(mode,mode_age),
                          'ev_charge_slots':reading('12:00-14:00',0)}
                if status is not None:
                    readings['ev_status']=reading(status,0)
                db.execute('INSERT INTO snapshots VALUES (?,?)',(at,json.dumps(dict(connected=True,readings=readings))))
            record(t+5,'Dynamic Charging')
            record(t+1805,'Max Charge')
            record(t+3605,'unknown')
            record(t+5405,'Dynamic Charging',power=0)
            record(t+7205,'Dynamic Charging',mode_age=1201)
            record(t+9005,'Dynamic Charging',power_age=10) # previous half-hour, no current evidence
            record(t+10805,'Smart Charging',power=0,status='charging')
            record(t+10860,'Max Charge',power=0)
            record(t+12605,'smart_charging',power=0,status='charging')
            active,smart,max_slots=recovery.observed_charging_slots(db)
            self.assertEqual(smart,{t,t+12600})
            self.assertEqual(max_slots,{t+1800,t+10800})
            self.assertIn(t+3600,active)
            self.assertNotIn(t+5400,active)
            self.assertNotIn(t+9000,active)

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
            self.assertAlmostEqual(day['batteryHousePeakKwh'],1)
            self.assertEqual(day['batteryHouseCheapKwh'],0)
            self.assertEqual(day['peakTariffIntervals'],1)
            self.assertAlmostEqual(day['batteryHousePeakGbp'],.2219)
            self.assertFalse(day['complete'])
            self.assertAlmostEqual(day['recoveryGbp'],.2819)
            self.assertAlmostEqual(out['lifetime']['recoveryGbp'],.2819)
            smart = recovery.report(db, hist, finance.boundary(self.day), ({t}, {t}, set()))
            self.assertEqual(smart['lifetime']['smartCheapIntervals'], 1)
            self.assertAlmostEqual(smart['lifetime']['evExcludedKwh'], 1)
            self.assertAlmostEqual(smart['lifetime']['recoveryGbp'], .06)
            est['evLowKwh'] = .5
            mismatch = recovery.report(db, hist, finance.boundary(self.day))
            self.assertEqual(mismatch['lifetime']['importMismatchIntervals'], 1)
            self.assertEqual(mismatch['days'][-1]['matchedIntervals'], 0)
            self.assertAlmostEqual(mismatch['lifetime']['recoveryGbp'], .06)
            est['evLowKwh'] = 0
            hist['tariffs']['export'].clear()
            partial = recovery.report(db, hist, finance.boundary(self.day))
            self.assertEqual(partial['days'][-1]['matchedIntervals'], 1)
            self.assertEqual(partial['days'][-1]['exportIntervals'], 1)
            self.assertAlmostEqual(partial['lifetime']['recoveryGbp'], .2219)
            self.assertAlmostEqual(partial['months'][0]['unpricedExportKwh'], .5)
            hist['streams']['gridExport'].clear()
            missing = recovery.report(db, hist, finance.boundary(self.day))
            self.assertIsNone(missing['days'][-1]['recoveryGbp'])
            self.assertEqual(db.total_changes, before)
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


    def test_happy_hour_only_posted_since_installation(self):
        import kraken_rewards
        with sqlite3.connect(':memory:') as db:
            accounting.initialize(db)
            items=[(str(i),day,'weekend-happy-hour',amount,status)
                   for i,(day,amount,status) in enumerate([
                       ('2026-10-04',23,'issued'),('2026-10-04',9,'issued'),
                       ('2026-11-01',149,'issued'),('2026-11-01',63,'issued'),
                       ('2026-11-09',1,'issued'),('2026-11-09',1,'pending'),
                       ('2026-11-09',100,'excluded')])]
            for _ in range(2):
                kraken_rewards.save(db,items,snapshot=True)
            out=recovery.report(db,accounting.read(db),finance.civil_start(date(2026,11,11)))
            for total in (out['lifetime'],out['months'][0]):
                self.assertAlmostEqual(total['recoveryGbp'],2.14)
                self.assertAlmostEqual(total['weekendHappyHourCreditGbp'],2.14)
                self.assertEqual(total['rewardCount'],4)
            self.assertAlmostEqual(next(d for d in out['days'] if d['day']=='2026-11-09')['recoveryGbp'],.02)

    def test_today_credit_only_and_future_excluded(self):
        import kraken_rewards
        with sqlite3.connect(':memory:') as db:
            accounting.initialize(db)
            kraken_rewards.save(db,[('a','2026-11-02','charge-pack',72,'issued'),
                                    ('b','2026-11-03','octopoints',218,'pending'),
                                    ('c','2026-11-04','octopoints',421,'issued')])
            out=recovery.report(db,accounting.read(db),self.start)
            self.assertAlmostEqual(out['lifetime']['recoveryGbp'],2.90)
            self.assertEqual(out['lifetime']['pendingCreditGbp'],0)
            self.assertAlmostEqual(out['lifetime']['octopointsCreditGbp'],2.18)
            self.assertEqual(out['lifetime']['rewardCount'],2)
            self.assertEqual(out['lifetime']['pendingCreditCount'],0)
            self.assertEqual(out['days'][-1]['recoveryGbp'],2.18)
            self.assertEqual(out['days'][-1]['day'],'2026-11-03')
            self.assertTrue(out['days'][-1]['creditOnly'])
            self.assertEqual(out['days'][-1]['expectedIntervals'],0)
            self.assertFalse(out['days'][-1]['complete'])
            # Issuance does not change the already recorded amount.
            kraken_rewards.save(db,[('b','2026-11-03','octopoints',218,'issued')])
            out=recovery.report(db,accounting.read(db),self.start)
            self.assertAlmostEqual(out['lifetime']['recoveryGbp'],2.90)
            self.assertAlmostEqual(out['lifetime']['octopointsCreditGbp'],2.18)
            self.assertEqual(out['lifetime']['pendingCreditGbp'],0)
            self.assertEqual(out['days'][-1]['recoveryGbp'],2.18)
            self.assertIsNone(out['forecast'])

    def test_posted_unbilled_pack_and_points_included_throughout_history(self):
        import kraken_rewards
        with sqlite3.connect(':memory:') as db:
            accounting.initialize(db)
            kraken_rewards.save(db,[
                ('old-pack','2026-11-29','charge-pack',1551,'issued'),
                ('old-points','2026-11-25','octopoints',421,'issued'),
                ('new-pack','2026-12-16','charge-pack',763,'pending'),
                ('new-points','2026-12-21','octopoints',218,'pending')])
            now=finance.civil_start(date(2026,12,21))+9*3600
            report=recovery.report(db,accounting.read(db),now)
            self.assertAlmostEqual(report['lifetime']['recoveryGbp'],29.53)
            self.assertEqual(report['lifetime']['pendingCreditGbp'],0)
            dec=next(m for m in report['months'] if m['month']=='2026-12')
            self.assertAlmostEqual(dec['recoveryGbp'],9.81)
            self.assertAlmostEqual(dec['chargePackRewardGbp'],7.63)
            self.assertAlmostEqual(dec['octopointsCreditGbp'],2.18)
            self.assertEqual(dec['rewardCount'],2)
            self.assertEqual(dec['pendingCreditCount'],0)


class EarlyDailyTests(unittest.TestCase):
    def test_calendar_cutoff_and_no_export_or_credit_income(self):
        day = finance.INSTALLATION
        key = str(day)
        rates = {(key, 'Low'): .04, (key, 'Standard'): .25}
        history = dict(foxcloudDaily=[
            dict(day=key, metric=k, kwh=v) for k, v in
            [('charge', 10), ('discharge', 8), ('export', 7), ('generation', 25)]])
        slots = range(finance.civil_start(day), finance.civil_start(day) + 86400, 1800)
        def meter(kwh):
            return [dict(start=t*1000, end=(t+1800)*1000, measured=True, value=kwh/48)
                    for t in slots]
        history['streams'] = dict(gridImport=meter(12), gridExport=meter(5))
        history['supplierEstimates'] = [
            dict(start=t*1000, end=(t+1800)*1000, homeLowKwh=6/48, homeStandardKwh=2/48,
                 evLowKwh=4/48, evStandardKwh=0, homeLowGbp=.24/48, homeStandardGbp=.5/48,
                 evLowGbp=.2/48, evStandardGbp=0, standingGbp=None, gbp=.94/48)
            for t in slots]
        start = finance.civil_start(day + timedelta(days=1))
        out = recovery.early_daily_scenario(history, start, self.today, rates)
        self.assertEqual(out['expectedDays'], 1)
        self.assertAlmostEqual(out['pricedSubtotalGbp'], .01)
        missing = recovery.early_daily_scenario(history, start, self.today, {})
        self.assertIsNone(missing['pricedSubtotalGbp'])
        self.assertEqual(missing['pricedDays'], 0)
        self.assertAlmostEqual(out['days'][0]['gridChargeKwh'], 8)
        self.assertAlmostEqual(out['days'][0]['meterExportKwh'], 5)
        history['supplierEstimates'][0]['evLowKwh'] = 0
        bad = recovery.early_daily_scenario(history, start, self.today, rates)
        self.assertIsNone(bad['pricedSubtotalGbp'])
        history['streams']['gridExport'].pop()
        gap = recovery.early_daily_scenario(history, start, self.today, rates)
        self.assertEqual(gap['days'][0]['reason'], 'incomplete_meter_day')
        self.assertIsNone(recovery.early_daily_scenario(history, None, self.today, rates))

    today = date(2026, 12, 26)

    def test_partial_day_and_missing_history_never_fill_ledger(self):
        with sqlite3.connect(':memory:') as db:
            accounting.initialize(db)
            t = finance.civil_start(date(2026, 10, 25)) + 7260
            db.execute("INSERT INTO foxcloud_samples VALUES (?,?,?,?,?)", (t,'charge',1,'offset',t))
            result = recovery.report(db, accounting.read(db), finance.civil_start(self.today))
            self.assertEqual(result['earlyDailyScenario']['expectedDays'], 20)
            self.assertIsNone(result['earlyDailyScenario']['pricedSubtotalGbp'])
            self.assertIsNone(result['lifetime']['recoveryGbp'])


if __name__=='__main__':
    unittest.main()
