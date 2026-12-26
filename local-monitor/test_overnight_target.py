from datetime import date, datetime
import unittest
from solar_report import slots, UK
from overnight_target import simulate, scenarios


class TargetTests(unittest.TestCase):
    def profile(self, demand, solar=None, day=date(2026,12,27)):
        rows = []
        for stamp in slots(day):
            key = datetime.fromtimestamp(stamp, UK).strftime('%H:%M')
            rows.append(dict(start=stamp,loadKwh=demand.get(key,0),solarKwh=(solar or {}).get(key,0)))
        return rows

    def test_reserve_and_peak_boundaries(self):
        for day in (date(2026,3,29),date(2026,10,25),date(2026,12,27)):
            p = simulate(self.profile({'05:00':10,'05:30':.95,'18:30':.95,'19:00':.95,'23:30':10},day=day),1)
            self.assertEqual((p['target0530Pct'],p['soc1900Pct'],p['soc2330Pct']),(40,20,10))

    def test_evening_demand_above_reserve(self):
        p = simulate(self.profile({'23:00':1.9}),1)
        self.assertEqual(p['target0530Pct'],25)
        self.assertEqual(p['soc2330Pct'],5)

    def test_late_solar_cannot_supply_morning(self):
        p = simulate(self.profile({'06:00':2.85},{'12:00':8}),1)
        self.assertEqual(p['target0530Pct'],35)
        self.assertEqual(min(r['socPct'] for r in p['trajectory']),5)

    def test_scenarios_and_missing(self):
        rows = self.profile({'09:00':1.9},{'09:00':.95})
        solar = dict(low=0,expected=.95,high=1.9)
        plans = scenarios(dict(status='complete',intervals=rows),solar)
        self.assertEqual([p['target0530Pct'] for p in plans.values()],[40,30,20])
        self.assertFalse(scenarios(dict(status='partial'),solar))
        self.assertNotIn('target0530Pct',simulate(rows[15:],1))
        self.assertNotIn('target0530Pct',simulate(self.profile({'12:00':9}),1))
