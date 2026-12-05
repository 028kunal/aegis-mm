import unittest
from dataclasses import replace
from aegis_mm.domain import Side, OrderIntent, MarketSnapshot
from aegis_mm.historical import ReplayConfig
from aegis_mm.edge_replay import replay_timed
from aegis_mm.edge_strategy import PublicMarkout, SelectiveEdge
from aegis_mm.simulator import Observation
from aegis_mm.ledger import FeeSchedule
from integration.test_historical import events, Quotes

class EdgeReplayTests(unittest.TestCase):
    def setUp(self):
        self.first='34200.000,1,1,10,9800,1'; self.c=ReplayConfig(fees=FeeSchedule(0,0))
    def test_persists_through_intervening_events(self):
        es=events([self.first,'34200.0005,1,3,1,9800,1','34200.002,4,2,3,9800,1','34200.003,4,2,4,9800,1'])
        r=replay_timed(es,Quotes(),self.c)
        self.assertEqual(r.financial.volume,5); self.assertEqual(r.financial.fills,2); self.assertEqual(r.refreshes,1)
    def test_expiry_and_activation(self):
        es=events([self.first,'34200.0005,4,2,3,9800,1','34200.100,4,2,3,9800,1'])
        r=replay_timed(es,Quotes(),self.c); self.assertEqual(r.financial.fills,0); self.assertEqual(r.refreshes,2)
    def test_equal_price_no_fill(self):
        r=replay_timed(events([self.first,'34200.002,4,2,3,9900,1']),Quotes(),self.c); self.assertEqual(r.financial.volume,0)
    def test_crossed_pending_cancel(self):
        es=events([self.first,'34200.0005,1,3,1,9800,1','34200.002,4,2,3,9800,1'],['10200,10,9800,10','9900,10,9700,10','10200,10,9800,10'])
        self.assertEqual(replay_timed(es,Quotes(),self.c).financial.volume,0)
    def test_halt_cancels(self):
        es=events([self.first,'34200.0005,7,0,0,-1,-1','34200.002,4,2,3,9800,1'])
        self.assertEqual(replay_timed(es,Quotes(),self.c).financial.volume,0)
    def test_deterministic_and_bounded(self):
        es=events([self.first]+[f'{34200+i/1000:.3f},4,2,100,9800,1' for i in range(1,30)])
        c=replace(self.c,position_limit=5)
        a=replay_timed(es,Quotes(),c); self.assertEqual(a,replay_timed(es,Quotes(),c)); self.assertLessEqual(a.financial.max_abs_position,5)
    def test_invalid_refresh(self):
        with self.assertRaises(ValueError): replay_timed((),Quotes(),self.c,refresh_ns=1)
    def obs(self,i,mid=100,signed=0,pos=0):
        return Observation(i,MarketSnapshot(i,mid-2,mid+2,10,10),mid,pos,0,0,signed,abs(signed))
    def test_delayed_side_label(self):
        l=PublicMarkout(horizon=2,alpha=1); l.update(self.obs(0,signed=3)); l.update(self.obs(1,mid=102)); self.assertEqual(l.count[Side.SELL],0)
        l.update(self.obs(2,mid=104)); self.assertEqual(l.loss[Side.SELL],4); self.assertEqual(l.count[Side.BUY],0)
    def test_missing_label_not_imputed(self):
        l=PublicMarkout(horizon=2); l.update(self.obs(0,signed=3)); l.update(self.obs(3)); self.assertEqual(l.count[Side.SELL],0)
    def test_soft_limit_and_fee(self):
        s=SelectiveEdge(); orders=s.quote(self.obs(0,mid=58000,pos=10)); self.assertEqual(len(orders),1); self.assertIs(orders[0].side,Side.SELL); self.assertGreaterEqual(orders[0].price_ticks,58007)
    def test_selective_causal(self):
        a,b=SelectiveEdge(),SelectiveEdge()
        for i in range(30): self.assertEqual(a.quote(self.obs(i,mid=100+i,signed=3)),b.quote(self.obs(i,mid=100+i,signed=3)))
        with self.assertRaises(ValueError): a.quote(self.obs(29))
