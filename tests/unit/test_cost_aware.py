import unittest
from dataclasses import replace
from aegis_mm.cost_aware import CostAware, CostPolicy, AegisCostAware, edge_numerator
from aegis_mm.domain import MarketSnapshot, OrderIntent, Side
from aegis_mm.ledger import MONEY_SCALE, FeeSchedule
from aegis_mm.simulator import Observation, Simulator, SimulationConfig, FixedSpread
from aegis_mm.market_tape import TapeConfig, Regime


def obs(ref=58000,pos=0,step=0):
    return Observation(step,MarketSnapshot(step,ref-5,ref+6,20,20),ref,pos,100000*MONEY_SCALE,100000*MONEY_SCALE,0,0)

class Burst:
    def quote(self,o):
        return (OrderIntent(Side.SELL,o.reference_ticks+1,4),)*3

class CostTests(unittest.TestCase):
    def test_policy(self):
        for kwargs in ({'maker_bps':10000},{'maker_bps':True},{'minimum_edge_ticks':-1},{'price_collar_ticks':0},{'allow_reducing_exception':1}):
            with self.subTest(kwargs=kwargs),self.assertRaises(ValueError): CostPolicy(**kwargs)

    def test_fee_floor_and_half_tick(self):
        for ref in (100,22000,58000,2**55+3):
            for fee in (0,1,10):
                o=obs(ref); p=CostPolicy(fee,1,10**16,False)
                orders=CostAware(FixedSpread(),p).quote(o)
                self.assertEqual(len(orders),2)
                for q in orders:
                    self.assertGreaterEqual(edge_numerator(q.side,q.price_ticks,2*ref+1,fee),2*MONEY_SCALE)
                    self.assertTrue(q.price_ticks<o.market.best_ask if q.side is Side.BUY else q.price_ticks>o.market.best_bid)

    def test_fee_widens(self):
        a=CostAware(FixedSpread(),CostPolicy(0)).quote(obs())
        b=CostAware(FixedSpread(),CostPolicy(1)).quote(obs())
        self.assertLess(b[0].price_ticks,a[0].price_ticks)
        self.assertGreater(b[1].price_ticks,a[1].price_ticks)

    def test_reduction_exception_capped(self):
        o=obs(pos=5); p=CostPolicy(1)
        q=CostAware(Burst(),p).quote(o)
        unsafe=[x for x in q if edge_numerator(x.side,x.price_ticks,2*o.reference_ticks+1,1)<2*MONEY_SCALE]
        self.assertLessEqual(sum(x.quantity for x in unsafe),5)
        self.assertEqual(sum(x.quantity for x in unsafe),5)

    def test_no_exception(self):
        o=obs(pos=5); q=CostAware(Burst(),CostPolicy(1,allow_reducing_exception=False)).quote(o)
        self.assertTrue(all(edge_numerator(x.side,x.price_ticks,2*o.reference_ticks+1,1)>=2*MONEY_SCALE for x in q))

    def test_collar_suppresses_impossible_price(self):
        a=CostAware(FixedSpread(),CostPolicy(100,price_collar_ticks=2))
        self.assertEqual(a.quote(obs()),())
        self.assertEqual(a.last_suppressed,2)

    def test_one_sided(self):
        o=obs(); o=replace(o,market=MarketSnapshot(0,o.reference_ticks,None,1,0))
        self.assertEqual(AegisCostAware().quote(o),())

    def test_simulation_invariants(self):
        for regime in Regime:
            with self.subTest(regime=regime):
                c=SimulationConfig(TapeConfig(150,29,regime),fees=FeeSchedule(1,1))
                a=Simulator(c).run(AegisCostAware(CostPolicy(1)))
                b=Simulator(c).run(AegisCostAware(CostPolicy(1)))
                self.assertEqual(a,b)
                self.assertTrue(all(abs(x.position)<=50 for x in a.records))
