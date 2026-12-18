from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch
import accounting
import backfill


class BackfillTests(unittest.TestCase):
    def test_meter_duplicates_gaps_and_bad_values(self):
        start=accounting.timestamp(backfill.START)
        def row(s,v=0):
            from datetime import datetime,timezone
            return dict(interval_start=datetime.fromtimestamp(s,timezone.utc).isoformat(),
                        interval_end=datetime.fromtimestamp(s+1800,timezone.utc).isoformat(),consumption=v)
        a,b=row(start),row(start+3600,0.1)
        result=backfill.consumption([a,a,b],start,start+7200)
        self.assertEqual(len(result),2)  # Missing half-hour stays missing.
        self.assertEqual(result[0][2],0)
        self.assertEqual(start,accounting.timestamp('2026-10-05T00:00:00+01:00'))
        with self.assertRaises(ValueError):backfill.consumption([a,row(start,0.1)],start,start+7200)
        with self.assertRaises(ValueError):backfill.consumption([row(start,-1)],start,start+7200)

    def test_unverified_import_not_priced_and_export_can_be_priced(self):
        with sqlite3.connect(':memory:') as db:
            accounting.initialize(db)
            db.executemany('INSERT INTO raw_meter_intervals VALUES (?,?,?,?)',[
                ('import',0,1800,1),('export',0,1800,1)])
            db.execute('INSERT INTO historical_export_rates VALUES (?,?,?)',(0,3600,0.12))
            result=accounting.read(db)
            self.assertEqual(result['streams']['gridImport'][0]['value'],1)
            self.assertEqual(result['tariffs']['import'],[])
            self.assertEqual(result['tariffs']['export'][0]['pence'],12)
            db.execute('INSERT INTO meter_intervals VALUES (?,?,?,?,?)',('import',0,1800,1,0.03327))
            self.assertEqual(len(accounting.read(db)['tariffs']['import']),1)
            db.execute('UPDATE raw_meter_intervals SET energy=2 WHERE direction="import"')
            self.assertEqual(accounting.read(db)['tariffs']['import'],[])  # Conflicting corrections block promotion.

    def test_export_rate_conflicts_and_negative_prices(self):
        with sqlite3.connect(':memory:') as db:
            accounting.initialize(db)
            db.execute('INSERT INTO raw_meter_intervals VALUES (?,?,?,?)',('export',0,1800,1))
            db.executemany('INSERT INTO historical_export_rates VALUES (?,?,?)',[(0,3600,-0.01),(0,1800,0.12)])
            self.assertEqual(accounting.read(db)['tariffs']['export'],[])
            db.execute('DELETE FROM historical_export_rates WHERE rate>0')
            self.assertEqual(accounting.read(db)['tariffs']['export'][0]['pence'],-1)

    def test_pagination_and_credentials_origin_guard(self):
        with patch.object(backfill,'get',side_effect=[dict(results=[1],next='https://api.octopus.energy/v1/page2'),dict(results=[2],next=None)]):
            self.assertEqual(backfill.pages('https://api.octopus.energy/v1/page1','private'),[1,2])
        for url in ['https://example.com/v1/data','http://api.octopus.energy/v1/data','https://api.octopus.energy.evil/v1/data']:
            with self.assertRaises(ValueError):backfill.get(url,'private')

    def test_failed_download_does_not_write_database(self):
        account=dict(properties=[dict(electricity_meter_points=[
            dict(mpan=mpan,is_export=direction=='export',meters=[dict(serial_number=backfill.SERIAL)],agreements=[])
            for direction,mpan in backfill.METERS.items()])])
        with tempfile.TemporaryDirectory() as tmp:
            path=Path(tmp)/'data.sqlite3'
            with sqlite3.connect(path) as db:db.execute('CREATE TABLE retained(value)');db.execute('INSERT INTO retained VALUES (1)')
            with patch.object(backfill,'get',return_value=account),patch.object(backfill,'pages',side_effect=RuntimeError('private')):
                with self.assertRaises(RuntimeError):backfill.run(dict(api_key='private',account_id='private'),path)
            with sqlite3.connect(path) as db:self.assertEqual(db.execute('SELECT value FROM retained').fetchone()[0],1)


if __name__=='__main__':unittest.main()
