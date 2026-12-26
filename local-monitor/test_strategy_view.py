import json
from pathlib import Path
import sqlite3
import tempfile
import unittest
from datetime import datetime
import strategy_view as s


class StrategyTests(unittest.TestCase):
    def test_different_forecast_runs_are_not_combined(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            now = datetime(2026,12,26,10,tzinfo=s.ZoneInfo('Europe/London')).timestamp()
            with sqlite3.connect(root/'solar_forecasts.sqlite3') as db:
                for table,item in [('latest',dict(issued='a')), ('demand_latest',dict(solarIssued='a',issued='b')),
                                   ('export_demo',dict(issued='c'))]:
                    db.execute('CREATE TABLE '+table+' (day TEXT,detail TEXT)')
                    db.execute('INSERT INTO '+table+' VALUES (?,?)',('2026-12-27',json.dumps(item)))
            data=s.view(root,now)
            self.assertIn('demand',data)
            self.assertNotIn('export',data)
            db.execute("UPDATE latest SET detail=?", (json.dumps(dict(issued='d')),))
            db.commit()
            self.assertNotIn('demand',s.view(root,now))
            db.close()
