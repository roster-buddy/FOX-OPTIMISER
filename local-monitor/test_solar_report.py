from datetime import date
import io
import sqlite3
import unittest
from unittest.mock import patch
import accounting
import solar_report as s


class SolarTests(unittest.TestCase):
    today = date(2026, 12, 26)

    def test_holdout_and_gap(self):
        past, actual = {}, {}
        for i in range(1, 61):
            for t in s.slots(self.today-i*s.DAY):
                past[t] = .01
                actual[t] = .02 if i > 7 else .04
        del actual[s.civil_start(self.today-s.DAY)+12*3600]
        scale, count, test = s.calibrate(self.today, past, actual)
        self.assertAlmostEqual(scale, 2)
        self.assertEqual((count,len(test)), (53,6))
        with self.assertRaises(ValueError):
            s.calibrate(self.today, {}, actual)

    def test_meter_sign_and_inverter_off(self):
        with sqlite3.connect(':memory:') as db:
            accounting.initialize(db)
            for m in ('meter2','load','charge','discharge'):
                db.executemany('INSERT INTO foxcloud_samples VALUES (?,?,?,?,?)',
                    [(t,m,-2 if m=='meter2' else int(t<1800 and m=='load'),'test',t)
                     for t in range(0,3601,300)])
            values = s.readings(db,0,3600)
            self.assertEqual(set(values), {0})
            self.assertAlmostEqual(values[0], 1)

    def test_hour_ending_and_dst(self):
        self.assertEqual(len(s.slots(date(2026,10,25))),50)
        self.assertEqual(len(s.slots(date(2026,3,29))),46)
        response = io.BytesIO(b'{"hourly":{"time":[3600,7200],"global_tilted_irradiance_previous_day1":[400,null]}}')
        with patch.object(s,'urlopen',return_value=response) as request:
            self.assertEqual(s.weather(52,-2,self.today,self.today,True),{0:.2,1800:.2})
            self.assertIn('azimuth=-70', request.call_args.args[0])
