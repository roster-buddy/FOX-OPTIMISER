import unittest
from datetime import date
import historical_comparison as h


class HistoryTests(unittest.TestCase):
    def row(self, **updates):
        row = dict(net=0.,price=.22,homeCost=0.,revenue=0.,ev=False,
                   cheap=False,clock='18:00',fixed=.12,agile=.3)
        row.update(updates)
        return row

    def test_shift_and_caps(self):
        rows = [self.row(cheap=True,price=.033,clock='05:00'),
                self.row(net=-.4),self.row(clock='19:00',agile=.01)]
        total, trace = h.optimise(rows,20,20,(.1,.1),'agile')
        self.assertLess(total,0)
        self.assertTrue(all(grid>=-1.75 and abs(flow)<=2.5 for _,_,_,grid,flow in trace))
        self.assertEqual(trace[-1][2],20)
        self.assertGreaterEqual(trace[-1][1],20)
        self.assertLessEqual(trace[0][2],45)

    def test_ev_and_reserve(self):
        for rows in ([self.row(ev=True)], [self.row(),self.row(clock='19:00',ev=True)]):
            with self.assertRaises(h.Pending):
                h.optimise(rows,25,15,(.1,.1),'agile')
        with self.assertRaises(h.Pending):
            h.optimise([self.row()],5,10,(.1,.1),'fixed')

    def test_tariffs_and_pack(self):
        rows = [self.row(net=1,homeCost=.2,revenue=.01)]
        values,_ = h.replay(rows,50,50,.71,(.1,.1))
        self.assertAlmostEqual(values[1],-.52)
        self.assertEqual(values[0],.22)
        self.assertEqual(values[2:],(.22,.22))

    def test_solar_limit_and_missing(self):
        rows = [self.row(net=-.3,t=0),self.row(net=-.5,t=1800)]
        h.constrain(rows,{0:[0,1800],1800:[-.2,1800]},{0})
        self.assertTrue(rows[0]['ev'])
        self.assertEqual([r['net'] for r in rows],[0,-.2])
        with self.assertRaises(h.Pending):
            h.constrain(rows,{},set())
        with self.assertRaises(h.Pending):
            h.prepare(rows,{})

    def test_clock_change(self):
        times=h.window(date(2026,10,25))
        rows=[self.row(t=t) for t in times]
        h.prepare(rows,dict.fromkeys(times,12))
        self.assertEqual(len(rows),50)
        self.assertEqual(sum(r['cheap'] for r in rows),14)
        self.assertEqual(sum(r['clock']=='19:00' for r in rows),1)
