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
import foxcloud_history as fox
import foxcloud_report


def response():
    return [
        dict(variable='chargeEnergyToTal',unit='kWh',values=[4,7,None,9]),
        dict(variable='dischargeEnergyToTal',unit='kWh',values=[3,5,2,8]),
        dict(variable='gridConsumption',unit='kWh',values=[10,7,6,5]),
        dict(variable='feedin',unit='kWh',values=[2,1,0,3]),
        dict(variable='PVEnergyTotal',unit='kWh',values=[0,0,0,0]),
    ]


class FoxCloudTests(unittest.TestCase):
    def test_sparse_day_validated_and_future_excluded(self):
        start=date(2026,11,2);end=date(2026,11,4)
        rows=fox.parse_report(response(),2026,11,start,end)
        self.assertIn(('2026-11-02','charge',7),rows)
        self.assertNotIn(('2026-11-03','charge',0),rows)
        self.assertTrue(all(start.isoformat()<=d<end.isoformat() for d,_,_ in rows))
        for bad in [
            [dict(variable='chargeEnergyToTal',unit='Wh',values=[1])],
            response()+response()[:1],
            [dict(variable='chargeEnergyToTal',unit='kWh',values=[1]*31)],
        ]:
            with self.assertRaises(ValueError):
                fox.parse_report(bad,2026,11,start,end)

    def test_auth_endpoint_fixed_and_redirect_rejected(self):
        requests=[]
        class Opener:
            def open(self,req,timeout):
                requests.append(req)
                return BytesIO(json.dumps(dict(errno=0,result=response())).encode())
        with patch.object(fox,'build_opener',return_value=Opener()):
            fox.get_report(dict(apiKey='fixture-key',deviceSN='fixture-device'),2026,11)
            with self.assertRaises(ValueError):
                fox.get_report(dict(apiKey='fixture-key',deviceSN='fixture-device',api_domain='https://example.com'),2026,11)
        self.assertEqual(len(requests),1)
        self.assertEqual(requests[0].full_url,fox.ORIGIN+fox.PATH)
        self.assertEqual(requests[0].get_method(),'POST')
        self.assertEqual(json.loads(requests[0].data)['dimension'],'month')
        self.assertIsNone(fox.NoRedirect().redirect_request())

    def test_full_report_recovery_idempotent_and_failed_request_preserves_data(self):
        now=finance.civil_start(date(2026,11,4))
        with tempfile.TemporaryDirectory() as t:
            path=Path(t)/'db'
            with patch.object(fox,'get_report',return_value=response()):
                first=fox.run({},path,now=now)
                self.assertEqual(fox.run({},path,now=now),first)
            with sqlite3.connect(path) as db:
                before=db.execute('SELECT COUNT(*) FROM foxcloud_daily').fetchone()[0]
                self.assertEqual(before,first)
                self.assertEqual(db.execute("SELECT COUNT(*) FROM foxcloud_daily WHERE day>='2026-11-04'").fetchone()[0],0)
            with patch.object(fox,'get_report',side_effect=[response(),ValueError('unavailable')]):
                with self.assertRaises(ValueError):
                    fox.run({},path,now=now)
            with sqlite3.connect(path) as db:
                self.assertEqual(db.execute('SELECT COUNT(*) FROM foxcloud_daily').fetchone()[0],before)

    def test_calendar_match_and_no_claimed_loss_or_savings(self):
        day=date(2026,11,2)
        start=finance.civil_start(day);end=finance.civil_start(day+timedelta(days=1))
        with sqlite3.connect(':memory:') as db:
            accounting.initialize(db)
            db.executemany('INSERT INTO foxcloud_daily VALUES (?,?,?,?)',[
                ('2026-11-02','charge',7,end),('2026-11-02','discharge',5,end),
                ('2026-11-02','import',7,end),('2026-11-02','export',1,end)])
            for s in range(start,end,1800):
                for direction in ('import','export'):
                    db.execute('INSERT INTO raw_meter_intervals VALUES (?,?,?,?)',(direction,s,s+1800,.1))
            report=foxcloud_report.report(accounting.read(db),end)
            r=report['days'][-1]
            self.assertAlmostEqual(r['meter']['import'],4.8)
            self.assertAlmostEqual(r['differences']['import'],2.2)
            self.assertAlmostEqual(r['chargeMinusDischargeKwh'],2)
            self.assertIsNone(r['energy']['pv'])
            self.assertIsNone(report['verifiedBatteryLossKwh'])
            self.assertIsNone(report['verifiedBatterySavingsGbp'])
            db.execute("DELETE FROM raw_meter_intervals WHERE direction='export' AND start=?",(start,))
            r=foxcloud_report.report(accounting.read(db),end)['days'][-1]
            self.assertIsNone(r['differences']['export'])


if __name__=='__main__':
    unittest.main()
