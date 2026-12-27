from datetime import date,timedelta
import unittest
from adaptive_agile import compare,simulate,Pending


class AdaptiveTests(unittest.TestCase):
    def setUp(self):
        self.day=date(2026,12,22)
        self.rows=[dict(cheap=i<12,ev=i==33,net=.05,price=.22,agile=.01 if i<32 else .2)
                   for i in range(48)]
        self.past=[(self.day-timedelta(days=i),(90,5,None,6)) for i in range(2,12)]

    def test_cutoff(self):
        def result(data):
            return compare(self.day,data,self.rows,50,10,[.05]*36)
        recent=[(self.day-timedelta(days=i),(85,5,None,2)) for i in range(2)]
        self.assertEqual(result(self.past),result(self.past+recent))
        with self.assertRaises(Pending):
            result(self.past[1:]+recent)

    def test_boundary_and_constraints(self):
        seen=[]
        def rate(soc):
            seen.append(soc)
            return .06
        def trace(end):
            return simulate(self.rows,50,end,(.105,.08),[.05]*36,True,rate,True)[1]
        rows=trace(5)
        self.assertEqual(seen,[rows[19][2]])
        self.assertEqual(rows,trace(90))
        self.assertEqual(rows[21][2],rows[20][2])
        self.assertGreaterEqual(rows[26][2],19.99999)
        self.assertTrue(all(net>=-1.75 and soc>=4.99999 for _,net,soc in rows))
