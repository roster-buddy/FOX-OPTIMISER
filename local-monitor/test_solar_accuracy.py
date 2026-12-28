import json
import sqlite3
import unittest
from datetime import date
from solar_accuracy import save, slots, DAY


class SolarAccuracyTests(unittest.TestCase):
    def setUp(self):
        self.db=sqlite3.connect(':memory:')
        self.addCleanup(self.db.close)
        self.db.execute('CREATE TABLE forecasts(day,detail)')
        self.db.execute('CREATE TABLE strategy_history(day,stage,plan)')
        self.day=date(2026,10,25)
        self.now=self.day+DAY
        self.actual={t:0 for t in slots(self.day)}
        self.noon=list(self.actual)[26]
        self.actual[self.noon]=1
        self.profile={str(t):v*2 for t,v in self.actual.items()}
        self.issued='2026-10-24T19:00:00+01:00'
        self.add()

    def add(self):
        detail=dict(day=str(self.day),issued=self.issued,halfHours=self.profile)
        self.db.execute('INSERT INTO forecasts VALUES (?,?)',(str(self.day),json.dumps(detail)))

    def test_paired_on_clock_change(self):
        p=dict(day=str(self.day),solarIssued='2026-10-24T23:00:00+01:00',
               solarProfile={str(t):v*.75 for t,v in self.actual.items()})
        self.db.execute("INSERT INTO strategy_history VALUES (?,'final',?)",(str(self.day),json.dumps(p)))
        w=save(self.db,self.actual,self.now)['windows'][0]
        self.assertEqual((w['count'],w['bias'],w['pairedEvening'],w['pairedFinal']),(1,1,1,.25))

    def test_missing_then_repaired_and_zero(self):
        del self.actual[self.noon]
        r=save(self.db,self.actual,self.now)
        self.assertIsNone(r['rows'][0]['actual'])
        self.assertIsNone(r['windows'][0]['mae'])
        self.actual[self.noon]=0
        w=save(self.db,self.actual,self.now)['windows'][0]
        self.assertEqual(w['mae'],2)
        self.assertEqual(w['paired'],0)

    def test_no_future_or_same_day_reconstruction(self):
        self.assertFalse(save(self.db,self.actual,self.day)['rows'])
        self.db.execute('DELETE FROM forecasts')
        self.issued='2026-10-25T11:00:00+00:00'
        self.add()
        self.assertFalse(save(self.db,self.actual,self.now)['rows'])

    def test_opposite_errors_do_not_cancel_across_noon(self):
        morning=self.noon-1800
        self.actual[morning]=1
        w=save(self.db,self.actual,self.now)['windows'][1]
        self.assertEqual(w['mae'],0)
        self.assertEqual([x['bias'] for x in w['split']],[-1,1])
        del self.actual[morning]
        self.assertFalse(save(self.db,self.actual,self.now)['windows'][1]['split'])

    def test_summer_noon_is_eleven_utc(self):
        from solar_report import periods
        from datetime import datetime,timezone
        noon=datetime(2026,7,1,11,tzinfo=timezone.utc).timestamp()
        self.assertEqual(periods([noon-1800,noon]),([noon-1800],[noon]))
