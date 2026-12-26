import sqlite3
import unittest
from unittest.mock import patch
from datetime import datetime
import solar_daily as s


class SolarDailyTest(unittest.TestCase):
    def setUp(self):
        self.now = datetime(2026,12,26,10,tzinfo=s.UK)
        self.day = self.now.date()
        self.store = sqlite3.connect(':memory:')
        self.addCleanup(self.store.close)
        self.sun = {t:float(t%86400 in (43200,45000))*.5 for t in range(
            s.civil_start(self.day-60*s.DAY), s.civil_start(self.day+2*s.DAY),1800)}

    def refresh(self,hour,mult=1,end=None):
        now = self.now.replace(hour=hour)
        def weather(lat,lon,first,last,archive):
            return self.sun if archive else {t:v*mult for t,v in self.sun.items()}
        with patch.object(s,'weather',weather), patch.object(s,'readings',return_value=self.sun):
            return s.run(None,self.store,52,-2,now,lambda:end or now)

    def test_hourly_refresh_preserves_first_evening(self):
        self.refresh(10)
        self.assertEqual(self.store.execute('SELECT count(*) FROM forecasts').fetchone()[0],0)
        self.refresh(19,2)
        r = self.refresh(20,3)
        self.assertEqual(self.store.execute('SELECT expected FROM forecasts').fetchone()[0],2)
        self.assertEqual(r['expected'],3)
        self.assertEqual(self.store.execute('SELECT count(*) FROM latest').fetchone()[0],2)
        self.assertEqual(len(r['halfHours']),48)

    def test_missing_data_and_midnight(self):
        self.refresh(19)
        with self.assertRaises(ValueError):
            self.refresh(23,2,self.now+s.DAY)
        del self.sun[s.civil_start(self.day+s.DAY)]
        with self.assertRaises(ValueError):
            self.refresh(20,3)
        self.assertEqual(self.store.execute('SELECT expected FROM forecasts').fetchone()[0],1)

    def test_meter_gap_excluded(self):
        self.refresh(19)
        self.assertEqual(len(s.scores(self.store,self.sun,self.day+2*s.DAY)),1)
        del self.sun[s.civil_start(self.day+s.DAY)+36000]
        self.assertFalse(s.scores(self.store,self.sun,self.day+2*s.DAY))

    def test_rising_radiation_conserves_hourly_energy(self):
        t=s.civil_start(self.day)
        values={x:.1 for x in s.slots(self.day)}
        values[t+3600]=values[t+5400]=.3
        r=s.profile(self.day,values,2)
        self.assertLess(r[t],r[t+1800])
        self.assertAlmostEqual(sum(r.values()),sum(values.values())*2)
