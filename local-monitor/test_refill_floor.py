import unittest
from datetime import datetime,timezone
import dynamic_plan as live
from forecast_replay import simulate


class RefillTests(unittest.TestCase):
    def test_live(self):
        t=int(datetime(2026,12,22,23,tzinfo=timezone.utc).timestamp())
        data=dict(rows=[[t,0,False,1]],importP=5)
        threshold=5/live.EFFICIENCY**2
        for price in (-1,0,5,threshold):
            self.assertFalse(live.schedule(2,data,{str(t):price}))
        self.assertAlmostEqual(live.schedule(2,data,{str(t):threshold+.001})[t],1.425)
        data['rows'][0][1]=1.9
        self.assertAlmostEqual(live.schedule(10,data,{str(t):12})[t],.6)

    def test_replay(self):
        rows=[dict(cheap=i<12,net=0,price=.22,agile=.066,ev=False) for i in range(48)]
        def trace():
            return simulate(rows,5,5,(.1,.05),[0]*36,True,target=30)[1]
        self.assertEqual(trace()[-1][2],30)
        rows[-1]['net']=.25
        self.assertEqual(trace()[-1][2],25)
        rows[-1]['agile']=.067
        self.assertAlmostEqual(trace()[-1][2],5)
        rows[-1]['ev']=True
        self.assertEqual(trace()[-1][2],30)
        rows[-1].update(ev=False,net=0)
        self.assertAlmostEqual(simulate(rows,5,5,(.1,.05),[0]*36,False,
            lambda soc:.04,target=30)[1][-1][2],30)
