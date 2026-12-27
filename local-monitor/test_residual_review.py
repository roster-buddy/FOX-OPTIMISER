import json
import sqlite3
import unittest
from residual_review import pairs, reports


class ResidualTests(unittest.TestCase):
    def test_nearest_and_cutoff(self):
        self.assertEqual(pairs({300:.06,600:.1},{320:5,305:6,691:10}),[(.06,6)])
        self.assertEqual(pairs({}, {320:5}),[])

    def test_deduplicate_convert_and_reject_stale(self):
        db=sqlite3.connect(':memory:')
        db.execute('CREATE TABLE snapshots(time,payload)')
        for t,stamp,unit in [(100,60,'Wh'),(120,60,'Wh'),(2000,120,'Wh'),(300,180,'W')]:
            r=dict(value=6000,unit=unit,last_reported='1970-01-01T00:%02d:00Z'%(stamp//60))
            db.execute('INSERT INTO snapshots VALUES (?,?)',(t,json.dumps(dict(readings=dict(battery_residual_energy=r)))))
        self.assertEqual(reports(db),{60:6})
