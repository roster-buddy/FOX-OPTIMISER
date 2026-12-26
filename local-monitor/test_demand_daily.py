from datetime import date
import unittest
import demand_daily as d


class DemandTests(unittest.TestCase):
    def setUp(self):
        self.history = dict(confirmedAbsences=[],learningWindows={})
        for window in ('42','90','365'):
            self.history['learningWindows'][window] = dict(profiles={
                kind:[dict(medianKwh=load,samples=8) for _ in range(48)]
                for kind,load in [('weekday',.1),('weekend',.2)]})

    def run_day(self,day='2026-12-27'):
        solar = {str(t):(.3 if i == 24 else 0)
                 for i,t in enumerate(d.slots(date.fromisoformat(day)))}
        return d.forecast(self.history,dict(day=day,halfHours=solar))

    def test_concurrent_solar_only(self):
        r = self.run_day()
        self.assertAlmostEqual(r['loadKwh'],9.6)
        self.assertAlmostEqual(r['shortfallKwh'],9.4)
        self.assertAlmostEqual(r['surplusKwh'],.1)
        self.assertAlmostEqual(self.run_day('2026-12-28')['loadKwh'],4.8)

    def test_fallback_then_missing(self):
        windows = self.history['learningWindows']
        windows['42']['profiles']['weekend'][0]['medianKwh'] = None
        self.assertEqual(self.run_day()['windows'][90],1)
        for w in windows.values():
            w['profiles']['weekend'][0]['medianKwh'] = None
        r = self.run_day()
        self.assertEqual(r['coverage'],47)
        self.assertIsNone(r['shortfallKwh'])
        self.assertIsNone(r['loadKwh'])

    def test_clock_and_absence(self):
        self.assertEqual(self.run_day('2026-03-29')['expected'],46)
        self.assertEqual(self.run_day('2026-10-25')['expected'],50)
        self.history['confirmedAbsences'] = [{'from':'2026-12-26','through':'2026-12-28'}]
        self.assertEqual(self.run_day()['status'],'confirmed absence')
