import unittest
from throughput_trace import intervals


class TraceTest(unittest.TestCase):
    def test_exact_times(self):
        power = [[(0,0),(300,0)],[(0,1),(300,3)]]
        a,b,row = next(intervals({240:4.1,60:4},power,{61:50}))
        self.assertEqual((a,b),(60,240))
        self.assertAlmostEqual(row[0],.1)
        self.assertAlmostEqual(row[2],.1)
        self.assertEqual(row[3:],(50,None))

    def test_exclusions(self):
        rows = intervals({0:4,60:3,1060:4,1120:5},[[],[]],{})
        self.assertEqual([r for a,b,r in rows],['reset','gap','missing power'])
