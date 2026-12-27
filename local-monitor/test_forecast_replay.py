import unittest
from datetime import date,timedelta
import json
import sqlite3
import forecast_replay as f


class ForecastTests(unittest.TestCase):
    def setUp(self):
        self.day=date(2026,12,22)
        self.times=f.window(self.day)
        self.rows=[dict(t=t,net=.05,ev=False,price=.22,homeCost=.01,revenue=0) for t in self.times]
        self.prices=dict.fromkeys(self.times,20)
        f.hist.prepare(self.rows,self.prices)

    def test_cutoff(self):
        past=[(self.day-timedelta(days=i),[i]*36) for i in range(9)]
        self.assertEqual(f.profile(past,self.day),[5]*36)
        with self.assertRaises(f.Pending):
            f.profile(past[:-1],self.day)

    def test_future_demand_and_closing_only_affect_later_results(self):
        def trace(end):
            return f.simulate(self.rows,50,end,(.10311,.06835),[.05]*36,True)[1]
        original=trace(5)
        self.rows[-1]['net']=2
        changed=trace(95)
        self.assertEqual(original[:-1],changed[:-1])
        self.assertEqual(original[-1][0],changed[-1][0])
        self.assertGreaterEqual(changed[26][2],19.99999)
        self.assertTrue(all(s>=4.999 and net>=-1.75 for _,net,s in changed))

    def test_ev(self):
        self.rows[12]['ev']=True
        for rolling in [True,False]:
            trace=f.simulate(self.rows,5,5,(.10311,.06835),[.05]*36,rolling)[1]
            self.assertEqual(trace[0][1:],(.05,100))

    def test_late_plan(self):
        db=sqlite3.connect(':memory:')
        db.execute('CREATE TABLE strategy_history(day,stage,saved,plan)')
        stamp='2026-12-21T23:30:00+00:00'
        db.execute('INSERT INTO strategy_history VALUES (?,?,?,?)',
                   (str(self.day),'final',stamp,json.dumps(dict(day=str(self.day),issued=stamp))))
        with self.assertRaises(f.Pending):
            f.archived(db,self.day,self.rows,5,5,0)

    def test_paired_archive_requires_fresh_updates(self):
        db=sqlite3.connect(':memory:')
        db.execute('CREATE TABLE strategy_history(day,stage,saved,plan)')
        db.execute('CREATE TABLE dynamic_inputs(start,detail)')
        stamp='2026-12-21T23:01:00+00:00'
        plan=dict(day=str(self.day),issued=stamp,agilePrices=self.prices,
                  agile=dict(status='modelled',sales=[],targetPct=100),
                  household=dict(trajectory=[dict(start=self.times[12])]),blocked=[],importP=3.3)
        db.execute('INSERT INTO strategy_history VALUES (?,?,?,?)',
                   (str(self.day),'final',stamp,json.dumps(plan)))
        for t in self.times[12:]:
            detail=dict(solarIssued=stamp,asOf=t-60,rows=[[t,.05,True,1]])
            db.execute('INSERT INTO dynamic_inputs VALUES (?,?)',(t,json.dumps(detail)))
        result=f.archived(db,self.day,self.rows,5,5,0)
        self.assertEqual(len(result),2)
        db.execute('DELETE FROM dynamic_inputs WHERE start=?',(self.times[13],))
        with self.assertRaises(f.Pending):
            f.archived(db,self.day,self.rows,5,5,0)
