import unittest
from dataclasses import replace
from aegis_mm.domain import Side
from aegis_mm.l2 import Depth
from aegis_mm.queue_replay import TapeTrade
from aegis_mm.l2_stream import Levels,depths,trades,events
from aegis_mm.l2_features import MicroFeatures
from aegis_mm.quote_ev import Config,Trial,Stats,QuoteEV,calibrate,exit_value,NS,HORIZONS


def book(ts,seq,b=10000,a=10002,q=100):
    return Depth(ts,seq,((b,q),(b-1,q)),((a,q),(a+1,q)))

def row(ts,kind,first,final,snap,side,price,qty):
    return dict(received_time=ts,event_time=ts,symbol='BTCUSDT',event_type=kind,first_update_id=first,final_update_id=final,last_update_id=snap,side=side,price=str(price),quantity=str(qty))

def raw():
    return [row(1,'snapshot',None,None,10,'bid',100,2),row(1,'snapshot',None,None,10,'ask',101,3),
            row(2,'update',11,11,None,'bid',100,1),row(3,'update',12,12,None,'ask',102,3),row(3,'update',12,12,None,'ask',101,0)]

class TestQueueEV(unittest.TestCase):
    def test_heap_delete_readd(self):
        l=Levels(-1); l.set(100,2); l.set(99,1); l.set(100,0); l.set(100,3)
        self.assertEqual(l.top(2),((100,3),(99,1))); self.assertEqual(l.top(2),((100,3),(99,1)))
    def test_stream_native_and_top(self):
        b=list(depths(raw(),0,10)); self.assertEqual([d.sequence for d in b],[1,2,3]); self.assertEqual(b[-1].asks[0],(102*10**8,3*10**8))
    def test_missing_anchor_and_gap(self):
        with self.assertRaises(ValueError): list(depths(raw()[2:],0,10))
        r=raw(); r[2]['first_update_id']=r[2]['final_update_id']=13
        with self.assertRaises(ValueError): list(depths(r,0,10))
    def test_trade_continuity_and_equal_time_order(self):
        r=dict(received_time=1,event_time=1,trade_time=1,symbol='BTCUSDT',trade_id=4,price='100',quantity='1',is_buyer_maker=True)
        t=list(trades([r],0,10))[0]; self.assertEqual(t.aggressor,Side.SELL)
        self.assertIsInstance(list(events([book(1,1)],[t]))[0],TapeTrade)
        with self.assertRaises(ValueError): list(trades([r,dict(r,trade_id=6)],0,10))
    def test_causal_features_and_expiry(self):
        f=MicroFeatures(); a=f.depth(book(0,1)); f.trade(TapeTrade(1,1,Side.BUY,10002,10)); b=f.depth(book(2,2,b=10001,a=10003)); c=f.depth(book(2*NS,3,b=10001,a=10003))
        self.assertEqual(a.trade_imbalance,0); self.assertEqual(b.trade_imbalance,1); self.assertEqual(c.trade_imbalance,0)
        self.assertGreater(b.volatility_bps,0); self.assertEqual(c.volatility_bps,0)
        with self.assertRaises(ValueError): f.depth(book(0,4))
    def test_partial_fill_and_markouts(self):
        cfg=Config(quantity=10,maker_bps=1,taker_bps=1)
        b=book(0,1); trial=Trial(b,MicroFeatures().depth(b),Side.BUY,0,cfg)
        trial.event(TapeTrade(500_000,1,Side.SELL,10000,1000)); self.assertFalse(trial.fills)
        trial.event(book(2_000_000,2)); trial.event(TapeTrade(3_000_000,2,Side.SELL,10000,104)); self.assertEqual(trial.fills[0].quantity,4)
        trial.event(book(103_000_000,3)); trial.event(book(1_003_000_000,4)); trial.event(book(5_003_000_000,5))
        self.assertTrue(trial.done(5_003_000_000)); r=trial.result(); self.assertEqual(r['filled'],4); self.assertFalse(r['missing']); self.assertAlmostEqual(r['exit_net_bps'][str(NS)],-2.)
    def test_cancel_timer_before_late_trade(self):
        b=book(0,1); trial=Trial(b,MicroFeatures().depth(b),Side.BUY,0,Config(quantity=10))
        trial.event(book(2_000_000,2)); trial.event(TapeTrade(NS+2_000_000,1,Side.SELL,10000,1000)); self.assertEqual(trial.result()['filled'],0)
    def test_cancel_deadline_inclusive(self):
        b=book(0,1); trial=Trial(b,MicroFeatures().depth(b),Side.BUY,0,Config(quantity=10))
        trial.event(book(2_000_000,2)); trial.event(TapeTrade(NS+1_000_000,1,Side.SELL,10000,110)); self.assertEqual(trial.result()['filled'],10)
    def test_late_label_censored(self):
        b=book(0,1); trial=Trial(b,MicroFeatures().depth(b),Side.BUY,0,Config(quantity=10))
        trial.event(book(2_000_000,2)); trial.event(TapeTrade(3_000_000,1,Side.SELL,10000,110)); trial.event(book(6*NS,3))
        self.assertTrue(trial.result()['missing'])
    def test_exit_depth(self):
        self.assertEqual(exit_value(book(1,1),Side.BUY,150),100*10000+50*9999)
        self.assertIsNone(exit_value(book(1,1),Side.BUY,201))
    def test_model_support_shrink_no_trade_and_freeze(self):
        bucket=('BUY',0,0,0,0)
        def stat(edge,n):
            s=Stats()
            for _ in range(n): s.add(dict(quantity=10,filled=5,activated=True,ambiguous=False,missing=False,markout_bps={str(h):edge for h in HORIZONS},exit_net_bps={str(h):edge for h in HORIZONS}))
            return s
        local,prior=stat(4,30),stat(2,60); model=QuoteEV({bucket:local},{bucket[:2]:prior})
        self.assertAlmostEqual(model.estimate(bucket).ev_bps,1.5)
        local.missing=1; self.assertIsNotNone(model.estimate(bucket)); self.assertIsNone(model.choose([(bucket,10)]))
        self.assertIsNone(QuoteEV({bucket:stat(100,1)},{bucket[:2]:prior}).estimate(bucket))
    def test_ambiguous_model_rejected(self):
        k=('SELL',0,0,0,0); s=Stats(attempts=30,fill_attempts=10,ambiguous=4,labeled=1,offered=10,filled=1)
        self.assertIsNone(QuoteEV({k:s},{k[:2]:s}).estimate(k))
    def test_calibration_clock_and_four_trials(self):
        feed=[book(i*NS,i+1) for i in range(20)]; tape=[TapeTrade(7*NS+1,1,Side.SELL,10000,1000)]
        counts,cells,priors=calibrate(events(feed,tape),0,20*NS,Config(quantity=10))
        self.assertEqual(counts['attempts'],4); self.assertEqual(sum(s.attempts for s in cells.values()),4); self.assertEqual(len(priors),4)
    def test_config_reject_overlapping_attempt_windows(self):
        with self.assertRaises(ValueError): Config(interval_ns=NS)

if __name__=='__main__': unittest.main()
