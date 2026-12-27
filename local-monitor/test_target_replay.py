import unittest
from target_replay import choose,model,replay,Pending


class TargetTests(unittest.TestCase):
    battery=model(.07,lambda s:.07)

    def test_prices_and_reserve(self):
        net=[0]*36
        self.assertEqual(choose(5,net,[.12]*36,12,self.battery)[0],100)
        low=choose(5,net,[.01]*36,12,self.battery)[0]
        self.assertTrue(20<=low<100)
        self.assertGreaterEqual(choose(75,net,[.01]*36,12,self.battery)[0],75)
        with self.assertRaises(Pending):
            choose(5,net,[.12]*35,12,self.battery)

    def test_solar_headroom(self):
        net=[0]*10+[-1]*8+[0]*18
        self.assertLess(choose(5,net,[0]*36,12,self.battery)[0],100)

    def test_future_readings_do_not_pick_target(self):
        rows=[dict(cheap=i<12,ev=False,net=.1,price=.22,agile=.08) for i in range(48)]
        a=replay(rows,10,5,[.1]*36,self.battery)
        rows[23].update(net=2,ev=True)
        b=replay(rows,10,90,[.1]*36,self.battery)
        self.assertEqual(a[0],b[0])
