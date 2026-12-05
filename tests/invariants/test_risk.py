import unittest
from dataclasses import replace
from random import Random

from aegis_mm.domain import MarketSnapshot, OrderIntent, Side
from aegis_mm.ledger import MONEY_SCALE
from aegis_mm.market_tape import Regime, TapeConfig
from aegis_mm.order_book import OrderBook
from aegis_mm.risk import RiskGate, RiskPolicy
from aegis_mm.simulator import FixedSpread, SimulationConfig, Simulator
from aegis_mm.strategy import AdaptiveMarketMaker

CASH = 100_000 * MONEY_SCALE
REF = 10_000


def market(seq=1):
    return MarketSnapshot(seq, REF-5, REF+5, 20, 20)


def gate(policy=RiskPolicy(), position=0):
    g = RiskGate(policy, 10, 6, CASH)
    assert g.begin(0, market(), REF, position, CASH)
    return g


class RiskTests(unittest.TestCase):
    def test_invalid_policy(self):
        for kw in ({'max_loss_units': 0}, {'max_drawdown_units': True},
                   {'max_proposals': -1}, {'max_position_notional_units': 1.5}):
            with self.subTest(kw=kw), self.assertRaises(ValueError):
                RiskPolicy(**kw)

    def test_price_collar_and_passivity(self):
        g = gate()
        for side, p, reason in ((Side.BUY, REF+5, 'would_cross'),
                                (Side.SELL, REF-5, 'would_cross'),
                                (Side.BUY, REF-101, 'price_collar')):
            self.assertEqual(g.reject_reason(0, OrderIntent(side,p,1),market(),0,()),reason)
        self.assertIsNone(g.reject_reason(0, OrderIntent(Side.BUY,REF,1),market(),0,()))

    def test_size_limit(self):
        self.assertEqual(gate().reject_reason(0,OrderIntent(Side.BUY,REF,7),market(),0,()),'order_size')

    def test_aggregate_exposure_not_netted(self):
        g = gate(position=3)
        b = OrderBook()
        b.submit('candidate', OrderIntent(Side.BUY,REF-2,5),post_only=True)
        b.submit('candidate', OrderIntent(Side.SELL,REF+2,6),post_only=True)
        self.assertEqual(g.reject_reason(0,OrderIntent(Side.BUY,REF-2,3),market(),3,b.active_orders()),'position_headroom')
        self.assertIsNone(g.reject_reason(0,OrderIntent(Side.BUY,REF-2,2),market(),3,b.active_orders()))

    def test_position_notional_exact_boundary(self):
        g = gate(RiskPolicy(max_position_notional_units=REF*3*MONEY_SCALE))
        self.assertIsNone(g.reject_reason(0,OrderIntent(Side.BUY,REF,3),market(),0,()))
        self.assertEqual(g.reject_reason(0,OrderIntent(Side.BUY,REF,4),market(),0,()),'position_notional')

    def test_resting_notional_exact_boundary(self):
        g = gate(RiskPolicy(max_resting_side_notional_units=REF*3*MONEY_SCALE))
        self.assertIsNone(g.reject_reason(0,OrderIntent(Side.BUY,REF,3),market(),0,()))
        self.assertEqual(g.reject_reason(0,OrderIntent(Side.BUY,REF,4),market(),0,()),'resting_notional')

    def test_loss_halt_latched(self):
        g = gate(RiskPolicy(max_loss_units=100))
        g.mark(1, REF, CASH-99)
        self.assertIsNone(g.halt_reason)
        g.mark(1, REF, CASH-100)
        self.assertEqual(g.halt_reason,'loss_limit')
        g.mark(0,REF,CASH+1000)
        self.assertFalse(g.begin(1,market(2),REF,0,CASH+1000))
        self.assertEqual(g.halt_reason,'loss_limit')

    def test_drawdown_halt_from_peak(self):
        g = gate(RiskPolicy(max_drawdown_units=100))
        g.mark(1,REF,CASH+1000)
        g.mark(1,REF,CASH+900)
        self.assertEqual(g.halt_reason,'drawdown_limit')

    def test_notional_breach_from_price_jump(self):
        g = gate(RiskPolicy(max_position_notional_units=REF*MONEY_SCALE),1)
        g.mark(1, REF+1, CASH+MONEY_SCALE)
        self.assertEqual(g.halt_reason,'position_notional_breach')

    def test_stale_or_missing_data(self):
        for step, seq in ((0,2),(1,1),(2,2)):
            g=gate()
            self.assertFalse(g.begin(step,market(seq),REF,0,CASH))
            self.assertEqual(g.halt_reason,'stale_or_missing_market')
        g=gate()
        self.assertEqual(g.reject_reason(0,OrderIntent(Side.BUY,REF,1),market(0),0,()),'stale_market')

    def test_one_sided_book(self):
        g=RiskGate(RiskPolicy(),10,6,CASH)
        m=MarketSnapshot(1,None,REF+5,0,3)
        self.assertFalse(g.begin(0,m,REF,0,CASH))
        self.assertEqual(g.reject_reason(0,OrderIntent(Side.BUY,REF,1),m,0,()),'one_sided_market')
        self.assertTrue(g.begin(1,market(2),REF,0,CASH))

    def test_exposure_assertion_detects_unapproved_orders(self):
        g=gate()
        b=OrderBook()
        b.submit('candidate',OrderIntent(Side.BUY,REF,11),post_only=True)
        with self.assertRaises(AssertionError):
            g.verify_exposure(0,b.active_orders())
        g.halt('manual')
        with self.assertRaises(AssertionError):
            g.verify_exposure(0,b.active_orders())

    def test_flood_strategy_cannot_bypass_gate(self):
        class Flood:
            def quote(self,o):
                return (OrderIntent(Side.BUY,o.reference_ticks+1000,1),
                        OrderIntent(Side.SELL,o.market.best_bid,1),
                        OrderIntent(Side.BUY,o.reference_ticks,100)) + tuple(
                        OrderIntent(Side.BUY,o.market.best_ask-1,4) for _ in range(20))
        c=SimulationConfig(TapeConfig(250,11),position_limit=9,max_order_size=5,
                           risk=RiskPolicy(max_proposals=8),verify_every=1)
        r=Simulator(c).run(Flood())
        d=dict(r.risk_rejections)
        for reason in ('price_collar','would_cross','order_size','position_headroom','proposal_limit'):
            self.assertGreater(d[reason],0)
        self.assertEqual(sum(d.values()),r.total_rejected_orders)
        self.assertTrue(all(abs(x.position)<=9 for x in r.records))

    def test_halt_stops_all_future_quotes_and_fills(self):
        c=SimulationConfig(TapeConfig(500,17,Regime.TREND_UP),risk=RiskPolicy(max_loss_units=1,max_drawdown_units=1),verify_every=1)
        r=Simulator(c).run(FixedSpread())
        self.assertIsNotNone(r.halt_step)
        self.assertIn(r.halt_reason,('loss_limit','drawdown_limit'))
        for x in r.records[r.halt_step+1:]:
            self.assertEqual(x.quoted_orders,0)
            self.assertEqual(x.agent_volume,0)
            self.assertEqual(x.position,r.records[r.halt_step].position)
            self.assertEqual(x.halt_reason,r.halt_reason)

    def test_risk_stress_all_regimes(self):
        for regime in Regime:
            for seed in (63,81):
                c=SimulationConfig(TapeConfig(200,seed,regime),verify_every=1)
                r=Simulator(c).run(AdaptiveMarketMaker())
                self.assertTrue(all(abs(x.position)<=c.position_limit for x in r.records))
                self.assertEqual(r.total_rejected_orders,sum(dict(r.risk_rejections).values()))
                if r.halt_step is not None:
                    self.assertTrue(all(x.agent_volume==0 for x in r.records[r.halt_step+1:]))
