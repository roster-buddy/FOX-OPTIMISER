from datetime import date,timedelta
from io import BytesIO
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

import accounting
import financial_adapter as finance
import foxcloud_samples as samples
import foxcloud_sample_report


class SampleTests(unittest.TestCase):
    def test_timestamps_offset_naive_and_dst(self):
        t=date(2026,11,2)
        s=finance.civil_start(t)
        for value in ('2026-11-02 00:00:00 GMT+0000','2026-11-02T00:00:00Z','2026-11-02 00:00:00'):
            self.assertEqual(samples.parse_timestamp(value)[0],s)
        self.assertEqual(samples.parse_timestamp('2026-10-20 12:00:00 BST')[0],samples.parse_timestamp('2026-10-20 11:00:00Z')[0])
        with self.assertRaises(ValueError):
            samples.parse_timestamp('2026-10-25 01:30:00')
        self.assertEqual(samples.parse_timestamp('2026-10-25 01:30:00 GMT+0000')[0]-samples.parse_timestamp('2026-10-25 01:30:00 GMT+0100')[0],3600)

    def test_sample_gap_and_slot_integration(self):
        e,seconds,slots=samples.integrate([(0,2),(300,2),(600,2),(1800,2),(2100,2)],0,3600,True)
        self.assertAlmostEqual(e,.5)
        self.assertEqual(seconds,900)
        self.assertEqual(slots[0][1],600)
        self.assertEqual(slots[1800][1],300)
        d=samples.summary([(0,'soc',50,'offset'),(3500,'soc',40,'offset')]+[(t,'discharge',1,'offset') for t in range(0,3600,300)],0,3600)
        self.assertEqual(d['socStart'],50);self.assertEqual(d['socEnd'],40)
        self.assertEqual(d['power']['discharge']['coverageSeconds'],3300)
        self.assertAlmostEqual(d['power']['discharge']['kwh'],3300/3600)

    def test_read_only_query_and_parse_samples(self):
        day=date(2026,11,2);start=finance.civil_start(day)
        data=[dict(variable='batDischargePower',unit='kW',data=[dict(time='2026-11-02 00:00:00 GMT+0000',value=1.2),dict(time='2026-11-02 00:05:00 GMT+0000',value=None)]),
              dict(variable='SoC',unit='%',data=[dict(time='2026-11-02 00:00:00 GMT+0000',value=82)]),
              dict(variable='ResidualEnergy',unit='0.01kWh',data=[dict(time='2026-11-02 00:00:00 GMT+0000',value=800)])]
        rows=samples.parse_samples(data,start,start+86400)
        self.assertEqual(len(rows),3)
        self.assertIn((start,'residual',8,'offset'),rows)
        requests=[]
        class Opener:
            def open(self,req,timeout):
                requests.append(req)
                return BytesIO(json.dumps(dict(errno=0,result=[dict(datas=data)])).encode())
        with patch.object(samples,'build_opener',return_value=Opener()):
            self.assertEqual(samples.get_samples(dict(apiKey='fixture',deviceSN='fixture'),start,start+86400),data)
            with self.assertRaises(ValueError):
                samples.get_samples(dict(apiKey='fixture',deviceSN='fixture',api_domain='https://example.com'),start,start+86400)
        self.assertEqual(len(requests),1)
        self.assertEqual(requests[0].full_url,samples.ORIGIN+samples.PATH)
        self.assertEqual(json.loads(requests[0].data)['begin'],start*1000)

    def test_refresh_newest_first_and_idempotent(self):
        now=finance.civil_start(date(2026,11,5))
        calls=[]
        def source(_c,start,end):
            calls.append(start)
            iso=__import__('datetime').datetime.fromtimestamp(start,__import__('datetime').timezone.utc).isoformat()
            return [dict(variable='SoC',unit='%',data=[dict(time=iso,value=50)])]
        with tempfile.TemporaryDirectory() as tmp:
            path=Path(tmp)/'db'
            with patch.object(samples,'get_samples',side_effect=source),patch.object(samples.time,'sleep'):
                self.assertEqual(samples.run({},path,recent=True,now=now),3)
                self.assertEqual(samples.run({},path,recent=True,now=now),3)
            self.assertGreater(calls[0],calls[1])
            with sqlite3.connect(path) as db:
                self.assertEqual(db.execute('SELECT COUNT(*) FROM foxcloud_samples').fetchone()[0],3)
                self.assertEqual(db.execute('SELECT COUNT(*) FROM foxcloud_sample_days').fetchone()[0],3)
            with patch.object(samples,'get_samples',side_effect=ValueError('unavailable')):
                with self.assertRaises(ValueError):
                    samples.run({},path,recent=True,now=now)
            with sqlite3.connect(path) as db:
                self.assertEqual(db.execute('SELECT COUNT(*) FROM foxcloud_samples').fetchone()[0],3)

    def test_rolling_repair_targets_only_missing_dates_and_rotates(self):
        end=date(2026,12,20)
        # A covered older date must not be re-requested; include both boundaries.
        complete=end-timedelta(days=4)
        with tempfile.TemporaryDirectory() as tmp:
            path=Path(tmp)/'db'
            a=finance.civil_start(complete);b=finance.civil_start(complete+timedelta(days=1))
            with sqlite3.connect(path) as db:
                accounting.initialize(db)
                db.executemany('INSERT INTO foxcloud_samples VALUES (?,?,?,?,?)',
                               [(t,m,0,'offset',b) for m in ('charge','discharge') for t in range(a,b+1,300)])
            first=samples.repair_dates(path,end)
            self.assertEqual(len(first),samples.REPAIR_LIMIT)
            self.assertNotIn(complete,first)
            self.assertTrue(all(end-timedelta(days=21)<=d<end-timedelta(days=3) for d in first))
            with sqlite3.connect(path) as db:
                db.executemany('INSERT INTO foxcloud_repair_attempts VALUES (?,?)',[(str(d),b) for d in first])
            second=samples.repair_dates(path,end)
            self.assertEqual(len(second),samples.REPAIR_LIMIT)
            self.assertFalse(set(first)&set(second))
            # A one-slot gap in an otherwise complete day is eligible again.
            with sqlite3.connect(path) as db:
                db.execute("DELETE FROM foxcloud_samples WHERE metric='discharge' AND time>? AND time<?",(a+3600,a+5400))
            self.assertIn(complete,samples.repair_dates(path,end))

    def test_repair_since_installation_and_cooldown(self):
        end=date(2026,12,28)
        with tempfile.TemporaryDirectory() as tmp:
            path=Path(tmp)/'db'
            samples.repair_dates(path,end)
            first=finance.INSTALLATION
            with sqlite3.connect(path) as db:
                db.executemany('INSERT INTO foxcloud_repair_attempts VALUES (?,?)',
                    [(str(first+timedelta(days=i)),finance.civil_start(end))
                     for i in range(1,(end-first).days)])
            self.assertEqual(samples.repair_dates(path,end),[first])
            with sqlite3.connect(path) as db:
                db.execute('INSERT INTO foxcloud_repair_attempts VALUES (?,?)',
                           (str(first),finance.civil_start(end)))
            self.assertEqual(samples.repair_dates(path,end),[])

    def test_nominal_gap_and_overlap_not_verified_savings(self):
        day=date(2026,11,2);start=finance.civil_start(day)
        d=samples.summary([(start,'soc',50,'offset'),(start+86100,'soc',60,'offset')]+[(t,'discharge',2,'offset') for t in range(start,start+2100,300)],start,start+86400)
        with sqlite3.connect(':memory:') as db:
            accounting.initialize(db)
            db.execute('INSERT INTO foxcloud_sample_days VALUES (?,?,?)',(day.isoformat(),json.dumps(d),start+86400))
            db.executemany('INSERT INTO foxcloud_daily VALUES (?,?,?,?)',[(day.isoformat(),'charge',8,start),(day.isoformat(),'discharge',6,start)])
            db.execute('INSERT INTO meter_intervals VALUES (?,?,?,?,?)',('export',start,start+1800,.5,.12))
            r=foxcloud_sample_report.report(accounting.read(db))
            self.assertEqual(r['lifetime']['nominalAdjustedGap']['value'],1)
            self.assertEqual(r['lifetime']['overlapIntervals'],1)
            self.assertAlmostEqual(r['lifetime']['overlapRevenue']['value'],.06)
            self.assertIsNone(r['verifiedBatteryLossKwh'])
            self.assertIsNone(r['verifiedBatteryExportGbp'])


if __name__=='__main__':
    unittest.main()
