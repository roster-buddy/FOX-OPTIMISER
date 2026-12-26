import unittest
import sqlite3
from unittest.mock import patch
import export_watch as watch


class ExportWatch(unittest.TestCase):
    def test_sources_and_threshold(self):
        db = sqlite3.connect(':memory:')
        watch.accounting.initialize(db)
        db.executemany('INSERT INTO foxcloud_samples VALUES (?,?,?,"offset",0)',
                       [(300,'export',4.737),(300,'meter2',-.2),(300,'discharge',5),
                        (600,'export',3.5),(900,'discharge',5)])
        data = dict(streams=dict(gridExport=[
            dict(start=i*1800000,end=(i+1)*1800000,value=v)
            for i,v in enumerate([1.56,1.75,2.447,3])]),billCredits=[])
        with patch.object(watch.accounting,'read',return_value=data):
            result = watch.report(db,5400)
        day = next(iter(result['days'].values()))
        self.assertEqual((day['fox'],day['meter'],day['foxHigh'],day['meterHigh']),(2,3,1,1))
        meter, fox = result['rows']
        self.assertEqual(meter['kw'],4.894)
        self.assertEqual((fox['solar'],fox['slotKwh']),(.2,1.56))
        self.assertNotIn('solar',meter)

    def test_clock_change(self):
        self.assertNotEqual(watch.local(1792886400),watch.local(1792890000))
