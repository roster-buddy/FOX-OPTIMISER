import sqlite3
import unittest
import energy_crosscheck as e


class EnergyCheck(unittest.TestCase):
    def test_endpoints(self):
        self.assertEqual(e.change({10:5,1790:6.2},0,1800),1.2)
        self.assertEqual(e.change({10:5,900:3,1790:6.2},0,1800),'reset or decrease')
        self.assertEqual(e.change({10:5},0,1800),'missing endpoint')

    def test_long_day_and_gap(self):
        db=sqlite3.connect(':memory:')
        e.accounting.initialize(db)
        d=e.date(2026,10,25)
        start,end=e.civil_start(d),e.civil_start(d+e.DAY)
        for k in e.KEYS:
            db.execute('INSERT INTO foxcloud_daily VALUES (?,?,25,0)',(str(d),k))
            db.executemany("INSERT INTO foxcloud_samples VALUES (?,?,1,'offset',0)",
                           [(t,k) for t in range(start,end+1,300)])
        result=e.compare(db,d,{'import':{t:.5 for t in range(start,end,1800)},'export':{}})
        self.assertAlmostEqual(result[1]['charge'],25)
        self.assertEqual(result[2],{'import':25})
        db.execute('DELETE FROM foxcloud_samples WHERE time=?',(start+600,))
        self.assertIsNone(e.compare(db,d,{}))
