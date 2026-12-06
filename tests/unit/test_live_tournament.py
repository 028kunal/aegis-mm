import unittest
from dataclasses import replace
from aegis_mm.domain import MarketSnapshot,OrderIntent,Side
from aegis_mm.ledger import MONEY_SCALE
from aegis_mm.live.oms import OMS,Limits,State
from aegis_mm.live.mock import MockVenue,MockLink,MockSession
from aegis_mm.live.tournament import TournamentPolicy,TournamentRunner
from aegis_mm.cost_aware import AegisCostAware,CostPolicy
from aegis_mm.strategy import StrategyConfig

class Static:
    def quote(self,o):
        return (OrderIntent(Side.BUY,98,2),OrderIntent(Side.SELL,102,2))

class TournamentTests(unittest.TestCase):
    def make(self,strategy=None,policy=None,limits=None):
        self.oms=OMS('tour',10000*MONEY_SCALE,limits or Limits())
        self.venue=MockVenue(10000*MONEY_SCALE)
        self.session=MockSession(self.oms,MockLink(self.venue,10,10),50)
        self.runner=TournamentRunner(self.session,strategy or Static(),policy or TournamentPolicy())
        self.seq=0
        return self.runner
    def tick(self,t,instrument='MOCK'):
        self.seq+=1
        return self.runner.on_market(instrument,MarketSnapshot(self.seq,99,101,20,20),t)
    def test_automatic_strategy(self):
        self.make(AegisCostAware(CostPolicy(maker_bps=1),StrategyConfig(size=2)))
        self.assertEqual(len(self.tick(1)),1)
        self.session.advance(21)
        self.assertEqual(self.oms.orders[0].state,State.LIVE)
    def test_cancel_waits(self):
        self.make(); cid,=self.tick(1)
        self.assertEqual(self.tick(22),())
        self.assertEqual(self.tick(25),())
        self.assertEqual(len(self.oms.orders),1)
        self.assertEqual(len(self.tick(42)),1)
        self.assertEqual(self.oms.orders[0].state,State.CANCELED)
    def test_funded_sell_clamped(self):
        self.make(); cid,=self.tick(1)
        self.session.fill(cid,1,22)
        self.tick(32); ids=self.tick(52)
        self.assertEqual(len(ids),2)
        self.assertEqual(self.oms.orders[-1].intent.quantity,1)
        self.assertEqual(self.oms.orders[-1].intent.side,Side.SELL)
    def test_rate_cap(self):
        self.make(policy=TournamentPolicy(max_new_per_window=1,rate_window_ns=100))
        self.tick(1);self.tick(22)
        self.assertEqual(self.tick(42),())
        self.assertEqual(len(self.tick(101)),1)
    def test_total_cap(self):
        self.make(policy=TournamentPolicy(max_new_orders=1))
        self.tick(1);self.tick(22)
        self.assertEqual(self.tick(42),())
        self.assertEqual(self.runner.attempts,1)
    def test_quantity_cap(self):
        self.make(policy=TournamentPolicy(max_quantity=1));self.assertEqual(self.tick(1),())
    def test_notional_cap(self):
        self.make(policy=TournamentPolicy(max_notional_units=1));self.assertEqual(self.tick(1),())
    def test_independent_oms(self):
        self.make(limits=Limits(order_quantity=1));self.assertEqual(self.tick(1),())
        self.assertEqual(self.runner.attempts,1)
        self.assertEqual(len(self.oms.orders),0)
    def test_window_and_end_cancel(self):
        self.make(policy=TournamentPolicy(start_ns=10,end_ns=100))
        self.assertEqual(self.tick(1),());self.assertEqual(len(self.tick(10)),1)
        self.runner.heartbeat(100);self.runner.heartbeat(120)
        self.assertEqual(self.oms.halt_reason,'tournament_end')
        self.assertEqual(self.oms.orders[0].state,State.CANCELED)
        self.assertTrue(all(self.session.compare().values()))
    def test_wrong_instrument(self):
        self.make()
        with self.assertRaises(ValueError): self.tick(1,'OTHER')
        self.assertTrue(self.oms.halt_reason)
        self.assertEqual(len(self.oms.orders),0)
    def test_stale_prior_feed(self):
        self.make(limits=Limits(market_age_ns=50))
        self.tick(1);self.assertEqual(self.tick(70),())
        self.assertEqual(self.oms.halt_reason,'stale_market')
    def test_strategy_failure(self):
        class Bad:
            def quote(self,o): return [OrderIntent(Side.BUY,98,1)]
        self.make(Bad())
        with self.assertRaises(ValueError): self.tick(1)
        self.assertTrue(self.oms.halt_reason)
    def test_disconnect_no_reopen(self):
        self.make();self.tick(1);self.session.disconnect(22)
        self.assertEqual(self.tick(23),())
        self.session.reconnect(24)
        self.assertEqual(self.tick(25),())
        self.assertTrue(self.oms.halt_reason)
    def test_one_sided_no_quotes(self):
        self.make();self.assertEqual(self.runner.on_market('MOCK',MarketSnapshot(1,99,None,20,0),1),())
    def test_invalid_policy(self):
        with self.assertRaises(ValueError): TournamentPolicy(start_ns=10,end_ns=10)
    def test_sequence_gap_fails_closed(self):
        self.make(); self.tick(1)
        with self.assertRaises(ValueError): self.runner.on_market('MOCK',MarketSnapshot(3,99,101,20,20),22)
        self.assertEqual(self.oms.halt_reason,'market_sequence_gap_or_reversal')
