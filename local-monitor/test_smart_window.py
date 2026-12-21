import json
import sqlite3
import unittest
from datetime import datetime, timezone
from smart_window import report, classify, LIMIT


class SmartWindowTest(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(":memory:")
        self.db.execute("CREATE TABLE snapshots (time REAL PRIMARY KEY,payload TEXT NOT NULL)")
        self.start = datetime(2026, 12, 21, 15, 0, tzinfo=timezone.utc).timestamp()

    def tearDown(self):
        self.db.close()

    def payload(self, stamp, state="charging", kw=6.519, mode="smart_charge", age=0):
        def read(value, unit=None, t=stamp-age):
            return {"value": value, "unit": unit, "status": "available",
                    "last_reported": datetime.fromtimestamp(t, timezone.utc).isoformat()}
        return {"connected": True, "readings": {
            "ev_status": read(state), "ev_power": read(kw, "kW"),
            "ev_charge_mode": read(mode, t=stamp-3600)}}

    def add(self, offset, **kwargs):
        stamp = self.start + offset
        self.db.execute("INSERT INTO snapshots VALUES (?,?)",
                        (stamp, json.dumps(self.payload(stamp, **kwargs))))

    def test_short_charge_latches_until_boundary(self):
        self.add(14*60)
        self.add(15*60)
        self.add(16*60, state="unplugged", kw=0)
        r = report(self.db, self.start+29*60)
        self.assertTrue(r["observedSmart"])
        self.assertTrue(r["candidate"])
        self.assertEqual(r["smartSeconds"], 60)
        self.assertFalse(r["supplierVerified"])
        self.assertEqual(r["end"], self.start+1800)
        self.assertFalse(report(self.db, self.start+1800)["observedSmart"])

    def test_old_or_stale_evidence_not_latched(self):
        self.add(-60)
        self.add(60, age=120)
        self.add(300, age=181)
        self.assertFalse(report(self.db,self.start+300)["observedSmart"])

    def test_max_withholds_candidate(self):
        self.add(60)
        self.add(120, mode="max_charge")
        r = report(self.db,self.start+120)
        self.assertTrue(r["observedSmart"])
        self.assertTrue(r["observedMax"])
        self.assertFalse(r["candidate"])

    def test_six_hours_uses_duration_not_slot_count(self):
        for offset in range(-LIMIT,1,60):
            self.add(offset)
        r = report(self.db,self.start)
        self.assertEqual(r["smartSeconds"],LIMIT)
        self.assertFalse(r["candidate"])
        self.assertEqual(r["unclassifiedSeconds"],86400-LIMIT)

    def test_gaps_and_mode(self):
        self.add(10)
        self.add(300)
        self.add(360,mode="max_charge")
        self.add(420,mode="max_charge")
        r = report(self.db,self.start+420)
        self.assertEqual(r["smartSeconds"],0)
        self.assertEqual(r["maxSeconds"],60)
        self.assertEqual(r["unclassifiedSeconds"],86340)

    def test_naive_timestamp_rejected(self):
        p = self.payload(self.start)
        p["readings"]["ev_power"]["last_reported"]="2026-12-21T15:00:00"
        self.assertEqual(classify(p,self.start)[0],"unknown")

    def test_overnight_ev_counts_but_idle_house_does_not(self):
        # At 15:00, six earlier hours straddle the regular overnight window.
        # The home battery is not an input to EV duration.
        for offset in range(-15*3600,-9*3600+1,60):
            self.add(offset)
        for offset in range(-9*3600+60,0,60):
            self.add(offset,state="plugged_in",kw=0)
        self.add(0)
        r=report(self.db,self.start)
        self.assertEqual(r["smartSeconds"],LIMIT)
        self.assertFalse(r["candidate"])
