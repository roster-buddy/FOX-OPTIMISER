from contextlib import redirect_stdout
from datetime import date
from io import StringIO
import sqlite3
import unittest
from unittest.mock import patch

import recovery_review as review


class ReviewTests(unittest.TestCase):
    def test_split(self):
        def classify(c,d,m,load,kwh):
            slots = {k:{0:[v,1800]} for k,v in
                     dict(charge=c,discharge=d,meter2=m,load=load).items()}
            return review.source(0,slots,0,kwh)
        self.assertEqual(classify(0,0,-.23,.068,.154),'solar')
        self.assertEqual(classify(0,1.7,0,.14,1.56),'battery')
        self.assertEqual(classify(0,.6,-.6,.2,1),'unknown')
        self.assertEqual(classify(0,.2,0,.2,1),'unknown')
        self.assertEqual(review.source(0,{k:{} for k in ('charge','discharge','meter2','load')},0,1),'unknown')

    def test_repricing(self):
        self.assertIsNone(review.compare([0],{0:1},{0:.12},{},0))
        self.assertIsNone(review.compare([0],{},{0:.12},{0:10},0))
        self.assertAlmostEqual(review.compare([0],{0:1},{0:.12},{0:-2},.71)[3],-.85)

    @patch('recovery_review.agile_prices')
    def test_read_only_clock_change(self, fetch):
        fetch.side_effect=lambda times,region:{t:20 for t in times}
        db=sqlite3.connect(':memory:')
        review.accounting.initialize(db)
        end=review.finance.boundary(date(2026,10,25))
        for t in range(end-50*1800,end,1800):
            db.execute("INSERT INTO meter_intervals VALUES ('export',?,?,.1,.12)",(t,t+1800))
        db.commit()
        db.execute('PRAGMA query_only=ON')
        db.execute('BEGIN')
        output=StringIO()
        with redirect_stdout(output):
            review.review(db,end+1)
        self.assertIn('Complete export and price days 1 of 21',output.getvalue())
        self.assertIn('0.6 0 1.0 0.4',output.getvalue())
