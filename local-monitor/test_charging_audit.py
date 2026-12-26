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
        self.assertEqual((r['pauseIntervals'],r['coveredPauseIntervals']), (4,1))
        self.assertEqual(r['coveredPauseDischargeKwh'],.7)

    def test_protection_independent_of_band_and_mode(self):
        r = self.audit([(1,0,1,0),(1,1,1,0),(0,1,1,0),(0,0,1,0)],
                       smart=range(4),maximum=[0])
        self.assertEqual(r['pauseIntervals'],4)
        self.assertTrue(r['outsideOvernight'][-1]['simulatePause'])
        self.assertEqual(r['additionalPauseIntervals'],3)

    def test_mismatch(self):
        r = self.audit([(1,0,3,0)],bad=True)
        self.assertEqual(r['rejectedSupplierIntervals'],1)
        self.assertEqual(r['pauseIntervals'],0)

    def test_december_21_ev_only_second_slot(self):
        t = finance.civil_start(date(2026,12,21)) + 15*3600
        estimates, imports = {}, {}
        for slot, energy in ((t,.455),(t+1800,2.51)):
            row = dict(start=slot*1000,end=(slot+1800)*1000)
            imports[slot] = dict(row,value=energy)
            estimates[slot] = dict(row,homeLowKwh=0,homeStandardKwh=0,
                                   evLowKwh=energy,evStandardKwh=0)
        r = charging_audit(t,t+3600,estimates,imports,
                           {t:[1.3445,1800],t+1800:[.0369,1800]},({t},{t},set()))
        self.assertAlmostEqual(r['coveredPauseDischargeKwh'],1.3814)
        self.assertAlmostEqual(r['additionalCoveredDischargeKwh'],.0369)
        for row in r['outsideOvernight']:
            self.assertEqual(row['homeBand'],'unknown')
            self.assertFalse(row['reviewHomeCharging'])
            self.assertEqual(row['simulatedBatteryExportKwh'],0)
            self.assertEqual(row['simulatedDischargeKwh'],0)

    def test_waiting_and_active_without_supplier(self):
        r = self.audit([(1,0,0,0)],maximum=[0])
        self.assertEqual(r['pauseIntervals'],0)
        t = finance.civil_start(date(2026,12,21))
        r = charging_audit(t,t+1800,{},{},{},({t},set(),set()))
        self.assertEqual(r['overnightPauseIntervals'],1)
        self.assertIsNone(r['overnightCoveredDischargeKwh'])
        self.assertEqual(r['pauseIntervals'],0)
