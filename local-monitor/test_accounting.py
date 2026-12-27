from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import sqlite3
import subprocess
import shutil
import unittest
import accounting


def batch(day='2026-12-16', rate=0.12, standing=0.49):
    start = datetime.fromisoformat(day).replace(tzinfo=timezone.utc)
    charges = []
    for i in range(48):
        charges.append(dict(start=(start+timedelta(minutes=i*30)).isoformat(),
                            end=(start+timedelta(minutes=(i+1)*30)).isoformat(),
                            consumption=0.1, rate=rate, raw_cost=round(0.1*rate,6)))
    return dict(charges=charges, unit_of_measurement='GBP',standing_charge=standing,
                total_without_standing_charge=round(4.8*rate,2),last_reset=start.isoformat())


class AccountingTests(unittest.TestCase):
    def test_invalid_batches_rejected_and_negative_tariff_allowed(self):
        self.assertIsNotNone(accounting.extract(batch(rate=-0.12)))
        for mutate in [
            lambda b:b['charges'].pop(5),
            lambda b:b['charges'].append(b['charges'][0]),
            lambda b:b['charges'][0].update(consumption=-1),
            lambda b:b['charges'][0].update(raw_cost=99),
            lambda b:b.update(total_without_standing_charge=99),
            lambda b:b['charges'][0].update(start='2026-12-16T00:00:00'),
        ]:
            b=batch();mutate(b)
            self.assertIsNone(accounting.extract(b))

    def test_persistence_dedup_corrections_and_standing_separate(self):
        with sqlite3.connect(':memory:') as db:
            accounting.initialize(db)
            readings={key:dict(accounting=accounting.extract(batch(rate=rate,standing=standing)))
                      for key,rate,standing in [('previous_import_cost',0.22,0.49),('previous_export_income',0.12,0)]}
            now=datetime(2026,12,18,tzinfo=timezone.utc).timestamp()
            accounting.save(db,readings,now);accounting.save(db,readings,now)
            self.assertEqual(db.execute('SELECT COUNT(*) FROM meter_intervals').fetchone()[0],96)
            result=accounting.read(db);day=result['providerDays'][0]
            self.assertAlmostEqual(day['importCost'],1.056)
            self.assertAlmostEqual(day['pnl'],-0.48)
            self.assertAlmostEqual(day['netCostIncludingStanding'],0.97)
            self.assertEqual(day['standingCharge'],0.49)
            self.assertNotIn('token',json.dumps(result))
            # Repeated provider updates replace the interval, never add it twice.
            readings['previous_import_cost']['accounting']=accounting.extract(batch(rate=0.20))
            accounting.save(db,readings,now)
            self.assertAlmostEqual(accounting.read(db)['providerDays'][0]['importCost'],0.96)

    @unittest.skipUnless(shutil.which("node"), "Node integration runs on the development host and CI")
    def test_midnight_records_cannot_fill_2330_day_until_adjacent_batch(self):
        with sqlite3.connect(':memory:') as db:
            accounting.initialize(db)
            now=datetime(2026,12,18,tzinfo=timezone.utc).timestamp()
            def save(day):
                accounting.save(db,{key:dict(accounting=accounting.extract(batch(day=day)))
                                   for key in ['previous_import_cost','previous_export_income']},now)
            def check(expected):
                source="""const fs=require('fs'),r=require('./fox-recorded-data.js'),d=require('./fox-actual-costs.js');
                const input=JSON.parse(fs.readFileSync(0,'utf8'));
                const result=r.price(input.streams.gridImport,input.tariffs.import,d.windowFor('2026-12-16'),Date.parse('2026-12-18T00:00Z'));
                if(result.available!==EXPECTED)throw Error(JSON.stringify(result));
                """.replace('EXPECTED',str(expected).lower())
                subprocess.run(['node','-e',source],input=json.dumps(accounting.read(db)),text=True,check=True,cwd=Path(__file__).parent.parent)
            save('2026-12-16');check(False)
            save('2026-12-15');check(True)


if __name__=='__main__':
    unittest.main()
