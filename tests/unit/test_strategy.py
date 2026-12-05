import unittest
from dataclasses import replace
from aegis_mm.domain import MarketSnapshot, Side
from aegis_mm.ledger import MONEY_SCALE
from aegis_mm.simulator import Observation, Simulator, SimulationConfig
from aegis_mm.market_tape import TapeConfig, Regime
from aegis_mm.strategy import AdaptiveMarketMaker, InventoryAware, StrategyConfig


def obs(step=0, ref=10000, pos=0, width=10, signed=0, total=0, agent_signed=0, markout=0):
    return Observation(step, MarketSnapshot(step,ref-width,ref+width,20,20),ref,pos,
                       100000*MONEY_SCALE,100000*MONEY_SCALE,signed,total,agent_signed,markout)


class StrategyTests(unittest.TestCase):
    def test_config_validation(self):
        for kw in ({'alpha':0},{'vol_weight':float('nan')},{'size':11},
                   {'position_limit':True},{'toxicity_weight':-1},{'base_half_spread':0}):
            with self.subTest(kw=kw), self.assertRaises(ValueError):
                StrategyConfig(**kw)

    def test_initial_passive_quote(self):
        a=AdaptiveMarketMaker(); q=a.quote(obs())
        self.assertEqual(len(q),2)
        self.assertLess(q[0].price_ticks,q[1].price_ticks)
        self.assertEqual(a.last_decision.orders,q)
        self.assertLess(q[0].price_ticks,10010)
        self.assertGreater(q[1].price_ticks,9990)

    def test_inventory_skew(self):
        flat=AdaptiveMarketMaker().quote(obs())
        long=AdaptiveMarketMaker().quote(obs(pos=25))
        short=AdaptiveMarketMaker().quote(obs(pos=-25))
        self.assertLess(long[0].price_ticks,flat[0].price_ticks)
        self.assertGreater(short[1].price_ticks,flat[1].price_ticks)
        self.assertLess(long[0].quantity,long[1].quantity)
        self.assertGreater(short[0].quantity,short[1].quantity)

    def test_position_headroom(self):
        for cls in (AdaptiveMarketMaker,InventoryAware):
            for pos in range(-50,51):
                for q in cls().quote(obs(pos=pos)):
                    self.assertLessEqual(q.quantity,50-q.side.sign*pos)
                    self.assertLessEqual(q.quantity,10)

    def test_volatility_widens(self):
        calm, wild=AdaptiveMarketMaker(),AdaptiveMarketMaker()
        for step in range(20):
            calm.quote(obs(step))
            wild.quote(obs(step,ref=10000+(-1)**step*12))
        self.assertGreater(wild.last_decision.half_spread,calm.last_decision.half_spread)

    def test_negative_markout_increases_toxicity(self):
        calm, toxic=AdaptiveMarketMaker(),AdaptiveMarketMaker()
        for step in range(15):
            calm.quote(obs(step))
            toxic.quote(obs(step,agent_signed=5,markout=-20*MONEY_SCALE))
        self.assertGreater(toxic.last_decision.signals.toxicity,.5)
        self.assertGreater(toxic.last_decision.half_spread,calm.last_decision.half_spread)
        self.assertLess(sum(q.quantity for q in toxic.last_decision.orders),sum(q.quantity for q in calm.last_decision.orders))

    def test_trend_and_flow_signals(self):
        a=AdaptiveMarketMaker()
        for step in range(10):
            a.quote(obs(step,ref=10000+step*3,signed=8,total=10))
        self.assertGreater(a.last_decision.signals.trend,0)
        self.assertGreater(a.last_decision.signals.flow_imbalance,0)
        self.assertGreater(a.last_decision.center_offset,0)

    def test_stale_observation_rejected(self):
        a=AdaptiveMarketMaker(); a.quote(obs(1))
        for step in (1,0):
            with self.assertRaises(ValueError): a.quote(obs(step))

    def test_one_sided_book(self):
        a=AdaptiveMarketMaker()
        self.assertEqual(a.quote(replace(obs(),market=MarketSnapshot(0,9999,None,1,0))),())
        self.assertEqual(a.last_decision.reason,'one_sided_market')

    def test_large_tick_integer_quotes(self):
        ref=2**55+3
        q=AdaptiveMarketMaker().quote(obs(ref=ref))
        self.assertEqual(q[0].price_ticks,ref-2)
        self.assertEqual(q[1].price_ticks,ref+2)

    def test_replay_determinism(self):
        sim=Simulator(SimulationConfig(TapeConfig(200,18)))
        self.assertEqual(sim.run(AdaptiveMarketMaker()),sim.run(AdaptiveMarketMaker()))

    def test_all_regimes_invariants(self):
        for regime in Regime:
            with self.subTest(regime=regime):
                sim=Simulator(SimulationConfig(TapeConfig(180,18,regime),position_limit=12,max_order_size=4,verify_every=1))
                a=AdaptiveMarketMaker(StrategyConfig(position_limit=12,size=4,max_order_size=4))
                r=sim.run(a)
                self.assertTrue(all(abs(x.position)<=12 for x in r.records))
                self.assertEqual(r.total_rejected_orders,0)
                self.assertGreater(r.total_agent_volume,0)
