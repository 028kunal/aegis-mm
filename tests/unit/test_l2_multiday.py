import unittest
from datetime import datetime,timezone
from aegis_mm.l2_multiday import plan,require_calibration_hour,pack_stats,unpack_stats,pack_cells,unpack_cells,aggregate,Coverage
from aegis_mm.quote_ev import Stats,HORIZONS

K=('BUY',0,0,0,1)
def stat(n):
    s=Stats()
    for _ in range(n): s.add(dict(quantity=10,filled=5,activated=True,ambiguous=False,missing=False,markout_bps={str(h):2. for h in HORIZONS},exit_net_bps={str(h):-1. for h in HORIZONS}))
    return s

class TestL2Multiday(unittest.TestCase):
    def test_frozen_plan(self):
        self.assertEqual(len(plan('pilot')),9); self.assertEqual(len(plan('full')),72); self.assertTrue(set(plan('pilot'))<=set(plan('full')))
        self.assertEqual({d.day for d in plan('full')},{1,2,3})
        with self.assertRaises(ValueError): require_calibration_hour(datetime(2026,11,6,20,tzinfo=timezone.utc))
    def test_stats_round_trip(self):
        s=stat(4); self.assertEqual(unpack_stats(pack_stats(s)).report(),s.report()); self.assertEqual(unpack_cells(pack_cells({K:s}))[K].report(),s.report())
    def test_tampered_count_rejected(self):
        d=pack_stats(stat(2)); d['filled']=100; self.assertRaises(ValueError,unpack_stats,d)
    def test_pooled_exact_counts_and_daily_support(self):
        h=plan('pilot'); cells,priors,days=aggregate([(h[0],{K:stat(2)}),(h[3],{K:stat(5)})]); s=cells[K]
        self.assertEqual(s.attempts,7); self.assertEqual(s.filled,35); self.assertEqual(s.report()['observed_ev_bps'],-.5); self.assertEqual(priors[K[:2]].attempts,7); self.assertEqual(len(days),2)
    def test_duplicate_and_future_rejected(self):
        h=plan('pilot')[0]; self.assertRaises(ValueError,aggregate,[(h,{}),(h,{})]); self.assertRaises(ValueError,aggregate,[(datetime(2026,11,4,4,tzinfo=timezone.utc),{})])
    def test_coverage(self):
        c=Coverage(0,100,10); c.add(1); c.add(95); self.assertEqual(c.verify()['events'],2)
        c=Coverage(0,100,10); c.add(25); c.add(99); self.assertRaises(ValueError,c.verify)
        self.assertRaises(ValueError,c.add,98)
    def test_empty_hour_rejected(self):
        self.assertRaises(ValueError,Coverage(0,100,10).verify)
if __name__=='__main__': unittest.main()
