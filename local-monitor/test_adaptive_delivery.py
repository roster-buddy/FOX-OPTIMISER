import unittest
from adaptive_delivery import estimate, score, valid


class DeliveryTest(unittest.TestCase):
    def test_prior_only(self):
        rows=[(80,20,None,4)]*10
        self.assertEqual(list(score(rows)),[])
        self.assertEqual(list(score(rows+[(80,20,None,5)])),[(1,1,'SOC')])

    def test_neighbours_and_missing_temperature(self):
        rows=[(80,20,20,4)]*7+[(80,20,30,5)]*10
        self.assertEqual(estimate(rows,80,20,20),(5,4,'SOC+temperature'))
        self.assertEqual(estimate(rows,80,20,None)[2],'SOC')
        self.assertEqual(estimate(rows[:7]+[(80,20,None,4)]*4,80,20,20)[2],'SOC')

    def test_reject_imbalance_and_charging(self):
        row=dict(startPct=80,endPct=20,charge=0,siteNet=4,difference=0,
                 octImport=0,foxImport=0,octExport=1,foxExport=1)
        self.assertTrue(valid(row))
        for change in (dict(charge=.5),dict(foxExport=2),dict(endPct=60)):
            self.assertFalse(valid(dict(row,**change)))
