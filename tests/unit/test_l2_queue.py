import unittest
from aegis_mm.domain import Side, OrderIntent
from aegis_mm.l2 import Depth, DepthBuilder
from aegis_mm.queue_replay import QueueVenue, TapeTrade, terminal_liquidation
from aegis_mm.ledger import Account, Lot

B,S=Side.BUY,Side.SELL

def depth(t=0,seq=0,bids=((100,5),(99,4)),asks=((102,5),(103,4))):
    return Depth(t,seq,bids,asks)

def trade(t,id,qty,side=S,price=100):
    return TapeTrade(t,id,side,price,qty)

class L2QueueTests(unittest.TestCase):
    def venue(self):
        v=QueueVenue(5,3,10,5)
        v.observe(depth())
        self.assertTrue(v.submit(OrderIntent(B,100,3)))
        return v
    def activate(self):
        v=self.venue(); v.observe(depth(10,1)); return v
    def test_depth_validation(self):
        for bids,asks in [(((99,1),(100,1)),((102,1),)),(((102,1),),((102,1),)),(((100,0),),((102,1),)),(((100,1),(100,2)),((102,1),))]:
            with self.assertRaises(ValueError): depth(bids=bids,asks=asks)
        self.assertIsNone(depth().queue_size(B,98)); self.assertEqual(depth().queue_size(B,101),0)
    def test_atomic_delta(self):
        b=DepthBuilder(); b.snapshot(depth()); d=b.delta(1,1,((B,100,0),(S,101,2)))
        self.assertEqual(d.bbo.best_bid,99); self.assertEqual(d.bbo.best_ask,101)
        with self.assertRaises(ValueError): b.delta(2,2,((B,102,4),))
        self.assertEqual(b.depth,d); self.assertTrue(b.faulted)
    def test_sequence_and_time(self):
        for t,seq in [(1,2),(1,0),(0,1)]:
            b=DepthBuilder(); b.snapshot(depth(1,0))
            with self.assertRaises(ValueError): b.delta(t,seq,())
    def test_activation_and_same_time(self):
        v=self.venue(); self.assertEqual(v.trade(trade(9,1,100)),0)
        v.observe(depth(10,1,bids=((100,8),(99,4))))
        self.assertEqual(v.orders[B].ahead,8); self.assertEqual(v.trade(trade(10,2,100)),0)
        self.assertEqual(v.trade(trade(11,3,9)),1)
    def test_partial_and_conservation(self):
        v=self.activate(); self.assertEqual(v.trade(trade(11,1,4)),0)
        self.assertEqual(v.trade(trade(12,2,2)),1); self.assertEqual(v.trade(trade(13,3,100)),2)
        self.assertEqual(v.position,3); self.assertNotIn(B,v.orders)
    def test_cancellation_no_credit(self):
        v=self.activate(); v.observe(depth(11,2,bids=((100,1),(99,4))))
        self.assertEqual(v.orders[B].ahead,5); self.assertEqual(v.trade(trade(12,1,4)),0)
    def test_cancel_latency(self):
        v=self.activate(); self.assertTrue(v.cancel(B)); self.assertFalse(v.submit(OrderIntent(B,100,1)))
        self.assertEqual(v.trade(trade(15,1,6)),1); self.assertEqual(v.trade(trade(16,2,10)),0)
        self.assertNotIn(B,v.orders)
    def test_wrong_side_price_and_duplicates(self):
        v=self.activate(); self.assertEqual(v.trade(trade(11,1,10,B)),0)
        self.assertEqual(v.trade(trade(12,2,10,price=99)),0); self.assertEqual(v.orders[B].ahead,5)
        with self.assertRaises(ValueError): v.trade(trade(13,2,1))
    def test_marketability_ambiguous(self):
        v=self.activate(); v.observe(depth(11,2,((98,3),),((100,3),(101,4))))
        self.assertEqual(v.ambiguous,1); self.assertEqual(v.trade(trade(12,1,100)),0)
    def test_position_limit(self):
        v=self.activate(); v.trade(trade(11,1,100)); v.observe(depth(12,2))
        self.assertFalse(v.submit(OrderIntent(B,100,3))); self.assertTrue(v.submit(OrderIntent(B,100,2)))
    def test_liquidation_long_short(self):
        initial=1_000_000_000
        for pos,expected in [(6, (5*100+99-6*101)*10000-(5*100+99)*2),(-6,(6*101-5*102-103)*10000-(5*102+103)*2)]:
            a=Account(initial,initial-pos*101*10000,pos,(Lot(pos,101),))
            r=terminal_liquidation(a,depth(),2)
            self.assertEqual(r.liquidated_units,expected); self.assertEqual(r.remaining_position,0); self.assertEqual(r.levels_used,2)
    def test_liquidation_incomplete_and_flat(self):
        a=Account(100000000,90000000,10,(Lot(10,100),))
        self.assertIsNone(terminal_liquidation(a,depth(),1).liquidated_units)
        self.assertEqual(terminal_liquidation(a,depth(),1).remaining_position,1)
        self.assertEqual(terminal_liquidation(Account(100,100),depth(),1).liquidated_units,0)
