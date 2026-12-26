import unittest
from datetime import date
import financial_adapter as finance
from investment_recovery import charging_audit


class ChargingAuditTests(unittest.TestCase):
    def audit(self, bands, smart=(), maximum=(), bad=False):
        start = finance.civil_start(date(2026, 11, 1)) + 12*3600
        stamps = [start+i*1800 for i in range(len(bands))]
        imports, estimates = {}, {}
        for t, (home, peak, low, standard) in zip(stamps, bands):
            row = dict(start=t*1000, end=(t+1800)*1000)
            imports[t] = dict(row, value=home+peak+low+standard+int(bad))
            estimates[t] = dict(row, homeLowKwh=home, homeStandardKwh=peak,
                                evLowKwh=low, evStandardKwh=standard)
        slots = lambda ids: {stamps[i] for i in ids}
        return charging_audit(start, stamps[-1]+1800, estimates, imports,
                              {start:[.7,1800]}, (slots(smart),slots(smart),slots(maximum)))

    def test_supplier_evidence_before_ohme(self):
        r = self.audit([(1,0,3,0),(0,0,3,0),(1,0,2,0),(0,1,0,.4)])
        self.assertEqual((r['homeLowIntervals'],r['evLowIntervals']), (2,3))
        self.assertEqual(r['evLowWithoutHomeLowIntervals'],1)
        self.assertEqual(r['evStandardKwh'],.4)
        self.assertEqual((r['pauseIntervals'],r['coveredPauseIntervals']), (2,1))
        self.assertEqual(r['coveredPauseDischargeKwh'],.7)

    def test_max_mixed_and_standard_block_pause(self):
        r = self.audit([(1,0,1,0),(1,1,1,0),(0,1,1,0),(0,0,1,0)],
                       smart=range(4),maximum=[0])
        self.assertEqual(r['pauseIntervals'],1)
        self.assertTrue(r['outsideOvernight'][-1]['simulatePause'])
        self.assertIsNone(r['coveredPauseDischargeKwh'])

    def test_mismatch(self):
        r = self.audit([(1,0,3,0)],bad=True)
        self.assertEqual(r['rejectedSupplierIntervals'],1)
        self.assertEqual(r['pauseIntervals'],0)
