import unittest
from dataclasses import replace
from aegis_mm.domain import MarketSnapshot, Side
from aegis_mm.simulator import Observation, SimulationConfig, Simulator
from aegis_mm.market_tape import TapeConfig, Regime
from aegis_mm.online import OnlineForecast, OnlineAdaptive, order_flow_imbalance
from aegis_mm.cost_aware import CostPolicy, edge_numerator
from aegis_mm.ledger import MONEY_SCALE


def obs(i,bid=100,ask=104,bq=12,aq=8,pos=0):
    return Observation(i,MarketSnapshot(i,bid,ask,bq,aq),(bid+ask)//2,pos,0,0,0,0)

class OnlineTests(unittest.TestCase):
    def test_ofi(self):
        old=obs(0).market
        self.assertGreater(order_flow_imbalance(old,obs(1,bq=20).market),0)
        self.assertLess(order_flow_imbalance(old,obs(1,aq=20).market),0)
        self.assertEqual(order_flow_imbalance(old,old),0)
    def test_causal_label(self):
        f=OnlineForecast(); a=f.update(obs(0)); self.assertEqual(a.observations,0)
        self.assertEqual(f.weights,[0]*4)
        self.assertEqual(f.update(obs(1,102,106)).observations,1)
        self.assertGreater(f.weights[0],0)
    def test_gap_and_stale(self):
        f=OnlineForecast(); f.update(obs(0)); self.assertEqual(f.update(obs(2)).observations,0)
        with self.assertRaises(ValueError): f.update(obs(2))
    def test_one_sided(self):
        f=OnlineForecast(); f.update(obs(0)); f.update(replace(obs(1),market=MarketSnapshot(1,None,104,0,8)))
        self.assertEqual(f.update(obs(2)).observations,0)
    def test_fee_and_passivity(self):
        p=CostPolicy(maker_bps=1,allow_reducing_exception=False); s=OnlineAdaptive(p)
        for i in range(100):
            o=obs(i,10000+i,10004+i)
            for q in s.quote(o):
                self.assertGreaterEqual(edge_numerator(q.side,q.price_ticks,o.market.best_bid+o.market.best_ask,1),2*MONEY_SCALE)
                self.assertTrue(q.price_ticks<o.market.best_ask if q.side is Side.BUY else q.price_ticks>o.market.best_bid)
    def test_bounded_and_deterministic(self):
        c=SimulationConfig(TapeConfig(100,7121,Regime.MIXED))
        r=Simulator(c).run(OnlineAdaptive()); self.assertEqual(r,Simulator(c).run(OnlineAdaptive()))
        self.assertTrue(all(abs(x.position)<=50 for x in r.records))
    def test_large_price(self):
        f=OnlineForecast(); x=2**53; f.update(obs(0,x,x+2)); f.update(obs(1,x+1,x+3)); self.assertGreater(f.weights[0],0)
