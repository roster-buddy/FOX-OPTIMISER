import unittest
from datetime import datetime
import dynamic_plan as d


class ClosingTests(unittest.TestCase):
    def test_limits(self):
        t=int(datetime(2026,12,27,19,tzinfo=d.UK).timestamp())
        self.assertAlmostEqual(d.closing(25,[(t-1800,1,False,1)],{}),20)
        self.assertAlmostEqual(d.closing(25,[(t,.15,False,1)],{t:1.75}),5)
        self.assertEqual(d.closing(25,[(t,.15,True,1)],{t:1.75}),25)
        self.assertEqual(d.closing(99,[(t,-1,False,1)],{}),100)
        self.assertAlmostEqual(d.closing(50,[(t,.95,False,1)],{}),40)
