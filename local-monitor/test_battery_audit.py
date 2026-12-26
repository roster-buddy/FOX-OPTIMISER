import unittest
from contextlib import redirect_stdout
from io import StringIO
import battery_audit as audit


class Audit(unittest.TestCase):
    def test_spike_hidden_by_average(self):
        with redirect_stdout(StringIO()):
            self.assertEqual(audit.screen('Fox', [(0,3.5),(300,4),(1800,5)],1,0,1800),[(4,300)])
            self.assertEqual(audit.screen('meter', [(0,1.56)],2,0,1800),[])
            self.assertEqual(audit.screen('meter', [(0,1.76)],2,0,1800),[(3.52,0)])

    def test_site_balance_and_gaps(self):
        data = {k:[(t,v) for t in range(0,1801,300)] for k,v in
                dict(load=1,meter2=-.5,charge=0,discharge=1,export=.5,soc=60).items()}
        data['import']=[(t,0) for t in range(0,1801,300)]
        self.assertAlmostEqual(audit.block(data,{0:0},{0:.25},0,1800)['difference'],0)
        self.assertIsNone(audit.block(data,{},{0:.25},0,1800))
        data['load'].pop(2)
        self.assertIsNone(audit.block(data,{0:0},{0:.25},0,1800))

    def test_swing_and_direction(self):
        r=dict(startPct=90,endPct=40,siteNet=4,charge=0,discharge=4)
        self.assertEqual(audit.calibrate([r]*5,1),(5,.08))
        self.assertEqual(audit.calibrate([r]*4,1),(4,None))
        self.assertEqual(audit.calibrate([r]*5,-1),(0,None))
        self.assertEqual(audit.calibrate([dict(r,charge=1)]*5,1),(0,None))

    def test_deduplicate_reports(self):
        import sqlite3
        import json
        db=sqlite3.connect(':memory:')
        db.execute('CREATE TABLE snapshots(time,payload)')
        payload=json.dumps(dict(readings=dict(export=dict(value=3700,unit='W',
            last_reported='1970-01-01T00:01:00Z'))))
        for t in (65,125):
            db.execute('INSERT INTO snapshots VALUES (?,?)',(t,payload))
        self.assertEqual(list(audit.snapshot_exports(db,0,180)),[(60,3.7)])
