import unittest
from dataclasses import replace

from aegis_mm.adapter import QuoteSession
from aegis_mm.domain import MarketSnapshot, OrderIntent, Side
from aegis_mm.ledger import MONEY_SCALE
from aegis_mm.simulator import FixedSpread, Observation

INITIAL = 100_000 * MONEY_SCALE


def obs(step=0, **changes):
    return replace(Observation(step, MarketSnapshot(step+1, 9998, 10002, 20, 20),
                               10000, 0, INITIAL, INITIAL, 0, 0), **changes)


class Proposer:
    def __init__(self, *orders): self.orders = orders
    def quote(self, observation): return self.orders


class AdapterTests(unittest.TestCase):
    def test_valid_passive_batch(self):
        session = QuoteSession(FixedSpread(), INITIAL)
        result = session.decide(obs(), cancel_confirmed=True)
        self.assertEqual(len(result.orders), 2)
        self.assertIsNone(result.halt_reason)

    def test_unconfirmed_cancel_latches(self):
        session = QuoteSession(FixedSpread(), INITIAL)
        self.assertEqual(session.decide(obs(), cancel_confirmed=False).halt_reason, 'unconfirmed_cancellation')
        self.assertFalse(session.decide(obs(), cancel_confirmed=True).orders)

    def test_duplicate_observation_halts(self):
        session = QuoteSession(FixedSpread(), INITIAL)
        session.decide(obs(), cancel_confirmed=True)
        self.assertEqual(session.decide(obs(), cancel_confirmed=True).halt_reason, 'stale_or_missing_market')

    def test_aggregate_reservation(self):
        q = OrderIntent(Side.BUY, 9999, 6)
        session = QuoteSession(Proposer(q, q), INITIAL, position_limit=10)
        result = session.decide(obs(), cancel_confirmed=True)
        self.assertEqual(result.orders, (q,))
        self.assertEqual(result.rejections, ('position_headroom',))

    def test_self_cross_rejected(self):
        b = OrderIntent(Side.BUY, 10001, 1)
        s = OrderIntent(Side.SELL, 9999, 1)
        result = QuoteSession(Proposer(b, s), INITIAL).decide(obs(), cancel_confirmed=True)
        self.assertEqual(result.orders, (b,))
        self.assertIn('would_self_cross', result.rejections)

    def test_invalid_input_halts(self):
        result = QuoteSession(FixedSpread(), INITIAL).decide(obs(previous_signed_volume=2), cancel_confirmed=True)
        self.assertEqual(result.halt_reason, 'invalid_observation')

    def test_malformed_strategy_halts(self):
        class Broken:
            def quote(self, o): return None
        result = QuoteSession(Broken(), INITIAL).decide(obs(), cancel_confirmed=True)
        self.assertEqual(result.halt_reason, 'strategy_failure')

    def test_one_sided_market_then_recovery(self):
        s = QuoteSession(FixedSpread(), INITIAL)
        a = s.decide(obs(market=MarketSnapshot(1, 9998, None, 20, 0)), cancel_confirmed=True)
        self.assertEqual(a.rejections, ('one_sided_market',))
        self.assertEqual(len(s.decide(obs(1), cancel_confirmed=True).orders), 2)
