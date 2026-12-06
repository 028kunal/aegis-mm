import unittest
from aegis_mm.domain import Side
from aegis_mm.l2 import Depth
from aegis_mm.queue_replay import TapeTrade
from aegis_mm.research.signals import Signals, FEATURE_NAMES, rank_ofi

S=10**9

def book(t,i,b=100,a=102,qb=10,qa=10):
    return Depth(t,i,((b,qb),(b-1,20)),((a,qa),(a+1,20)))

class SignalTests(unittest.TestCase):
    def warm(self):
        f=Signals()
        for i in range(6): frame=f.push(book(i*S,i))
        self.assertTrue(frame.ready)
        return f,frame
    def test_warmup_and_schema(self):
        f=Signals(); frame=f.push(book(0,0)); self.assertFalse(frame.ready)
        with self.assertRaises(ValueError): frame.quote_vector(Side.BUY,0,1)
        _,frame=self.warm(); self.assertEqual(len(frame.quote_vector(Side.BUY,0,1)),len(FEATURE_NAMES))
        self.assertEqual(len(set(FEATURE_NAMES)),len(FEATURE_NAMES))
    def test_imbalance_microprice(self):
        f=Signals(); a=f.push(book(0,0,qb=30,qa=10)); self.assertEqual(a.depth_imbalance[0],.5); self.assertGreater(a.microprice_offset_bps,0)
    def test_signed_orientation(self):
        f,_=self.warm(); a=f.push(book(6*S,6,qb=30,qa=10)); buy=a.quote_vector(Side.BUY,0,1); sell=a.quote_vector(Side.SELL,0,1)
        self.assertEqual(buy[1],-sell[1]); self.assertEqual(buy[6],-sell[6]); self.assertAlmostEqual(buy[2],sell[2])
    def test_multilevel_ofi(self):
        a=book(0,0); b=Depth(1,1,((100,10),(99,40)),((102,10),(103,20)))
        self.assertGreater(rank_ofi(a,b),0)
    def test_trade_decay(self):
        f,_=self.warm(); f.push(TapeTrade(5*S+1,10,Side.BUY,102,100)); f.push(TapeTrade(6*S,11,Side.SELL,100,100)); a=f.push(book(6*S,6))
        self.assertLess(a.windows[0].trade_imbalance,a.windows[-1].trade_imbalance); self.assertLess(a.windows[0].trade_imbalance,0)
    def test_no_future_mutation(self):
        f,a=self.warm(); saved=a.quote_vector(Side.BUY,0,1); f.push(book(6*S,6,b=101,a=103)); self.assertEqual(saved,a.quote_vector(Side.BUY,0,1))
    def test_gap_resets(self):
        f,_=self.warm(); a=f.push(book(8*S,6)); self.assertFalse(a.ready); self.assertEqual(f.resets,1); self.assertTrue(all(w.ofi==w.volatility_bps==0 for w in a.windows))
    def test_depth_sequence_latches(self):
        f=Signals(); f.push(book(0,0));
        with self.assertRaises(ValueError): f.push(book(1,2))
        with self.assertRaises(ValueError): f.push(book(1,1))
    def test_trade_sequence_latches(self):
        f=Signals(); f.push(TapeTrade(0,10,Side.BUY,102,1))
        with self.assertRaises(ValueError): f.push(TapeTrade(1,12,Side.BUY,102,1))
        self.assertTrue(f.faulted)
    def test_time_reversal_and_tie(self):
        for t in (4*S,5*S):
            f,_=self.warm()
            with self.assertRaises(ValueError): f.push(TapeTrade(t,1,Side.BUY,102,1))
    def test_unknown_level(self):
        _,a=self.warm()
        with self.assertRaises(ValueError): a.quote_vector(Side.BUY,2,1)
    def test_precision(self):
        f=Signals(); p=2**54
        a=f.push(book(0,0,p,p+1)); self.assertGreater(a.spread_bps,0)
        b=f.push(book(1,1,p+1,p+2)); self.assertGreater(b.windows[0].volatility_bps,0)
    def test_preanchor_trade_excluded(self):
        f=Signals(); f.push(TapeTrade(0,1,Side.BUY,102,100)); a=f.push(book(0,0)); self.assertEqual(a.windows[0].trade_imbalance,0)

class AuditTests(unittest.TestCase):
    def test_sample_clock_and_vectors(self):
        import sys
        from pathlib import Path
        sys.path.insert(0,str(Path(__file__).resolve().parents[2]/'benchmarks'))
        try:
            from signal_audit import audit_events
            stream=[book(i*S,i) for i in range(8)]
            result=audit_events(stream,0,9*S)
            self.assertEqual(result['sampled_seconds'],3)
            self.assertEqual(result['counts']['vectors'],12)
            self.assertEqual(result['counts']['unobserved_level'],12)
            self.assertEqual(set(result['feature_summary']),set(FEATURE_NAMES))
            with self.assertRaises(ValueError): audit_events(stream,0,4*S)
        finally:
            sys.path.pop(0)
