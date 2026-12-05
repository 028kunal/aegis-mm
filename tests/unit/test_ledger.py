import random
import unittest
from dataclasses import replace

from aegis_mm.domain import MarketSnapshot, OrderIntent, Side
from aegis_mm.ledger import DrawdownTracker, ExecutionLedger, FeeSchedule, MONEY_SCALE, midpoint_ticks_x2
from aegis_mm.order_book import Fill, OrderBook

S = MONEY_SCALE


def event(i, side=Side.BUY, price=100, qty=1):
    return Fill(i, 2*i-1, 2*i, "maker", "taker", side, price, qty)


class LedgerTests(unittest.TestCase):
    def setUp(self):
        self.ledger = ExecutionLedger({"maker": 10000*S, "taker": 10000*S}, FeeSchedule(1, 2))

    def test_double_entry_and_fees(self):
        self.ledger.record(event(1, qty=3))
        a = self.ledger.account("taker")
        b = self.ledger.account("maker")
        self.assertEqual((a.position, b.position), (3, -3))
        self.assertEqual(a.cash_units, 9700*S-600)
        self.assertEqual(b.cash_units, 10300*S-300)
        self.assertEqual(self.ledger.fee_pool_units, 900)
        self.ledger.verify_invariants(201)

    def test_fifo_partial_close(self):
        for f in (event(1, price=100, qty=3), event(2, price=110, qty=2),
                  event(3, Side.SELL, 120, 4)):
            self.ledger.record(f)
        a = self.ledger.account("taker")
        self.assertEqual(a.position, 1)
        self.assertEqual(a.lots[0].entry_ticks, 110)
        self.assertEqual(a.realized_gross_units, 70*S)
        self.assertEqual(a.unrealized_units(241), 105000)
        self.ledger.verify_invariants(241)

    def test_long_to_short_reversal(self):
        self.ledger.record(event(1, price=100, qty=2))
        self.ledger.record(event(2, Side.SELL, 105, 5))
        a = self.ledger.account("taker")
        self.assertEqual(a.position, -3)
        self.assertEqual(a.realized_gross_units, 10*S)
        self.assertEqual(a.lots[0].signed_quantity, -3)
        self.ledger.verify_invariants(200)

    def test_short_to_long_reversal(self):
        self.ledger.record(event(1, Side.SELL, 100, 2))
        self.ledger.record(event(2, Side.BUY, 95, 5))
        a = self.ledger.account("taker")
        self.assertEqual(a.position, 3)
        self.assertEqual(a.realized_gross_units, 10*S)
        self.ledger.verify_invariants(195)

    def test_flat_round_trip_loss(self):
        self.ledger.record(event(1, price=100, qty=2))
        self.ledger.record(event(2, Side.SELL, 90, 2))
        a = self.ledger.account("taker")
        self.assertEqual(a.lots, ())
        self.assertEqual(a.realized_gross_units, -20*S)
        self.assertEqual(a.pnl_units(999), -20*S-a.fees_units)

    def test_half_tick_exact(self):
        self.ledger.record(event(1))
        a = self.ledger.account("taker")
        self.assertEqual(a.unrealized_units(201), S//2)
        self.ledger.verify_invariants(201)

    def test_duplicate_idempotent_and_conflict(self):
        f = event(1)
        self.assertTrue(self.ledger.record(f))
        before = self.ledger.account("taker")
        self.assertFalse(self.ledger.record(f))
        with self.assertRaises(ValueError):
            self.ledger.record(replace(f, quantity=2))
        self.assertEqual(self.ledger.account("taker"), before)
        self.assertEqual(self.ledger.fill_count, 1)

    def test_bad_events_no_mutation(self):
        self.ledger.record(event(2))
        before = self.ledger.account("taker")
        for f in (event(1), replace(event(3), quantity=0), replace(event(3), price_ticks=True),
                  replace(event(3), taker="missing"), replace(event(3), maker="taker"),
                  replace(event(3), taker_side="BUY"), replace(event(3), maker_order_id=6)):
            with self.subTest(f=f), self.assertRaises(ValueError):
                self.ledger.record(f)
        self.assertEqual(self.ledger.account("taker"), before)
        self.assertEqual(self.ledger.fill_count, 1)

    def test_invalid_configuration(self):
        for value in (-1, True, 10001, 1.5):
            with self.assertRaises(ValueError):
                FeeSchedule(value, 0)
        with self.assertRaises(ValueError):
            ExecutionLedger({"": 1})
        with self.assertRaises(ValueError):
            ExecutionLedger({"a": -1})

    def test_exact_midpoint_avoids_float_rounding(self):
        bid = 2**53
        snapshot = MarketSnapshot(1, bid, bid+1, 1, 1)
        self.assertEqual(midpoint_ticks_x2(snapshot), 2*bid+1)
        self.assertNotEqual(int(snapshot.mid_ticks*2), midpoint_ticks_x2(snapshot))
        self.assertIsNone(midpoint_ticks_x2(MarketSnapshot(2, None, None, 0, 0)))

    def test_large_integer_precision(self):
        self.ledger.record(event(1, price=10**15+1, qty=10**6))
        a = self.ledger.account("taker")
        self.assertEqual(a.unrealized_units(2*(10**15+1)+1), 10**6*S//2)
        self.ledger.verify_invariants(2*(10**15+1)+1)

    def test_account_snapshot_immutable(self):
        before = self.ledger.account("taker")
        self.ledger.record(event(1))
        self.assertEqual(before.position, 0)
        with self.assertRaises(AttributeError):
            before.position = 2

    def test_real_order_book_integration(self):
        book = OrderBook()
        book.submit("maker", OrderIntent(Side.SELL, 100, 2))
        book.submit("maker", OrderIntent(Side.SELL, 101, 3))
        result = book.submit("taker", OrderIntent(Side.BUY, 101, 4), ioc=True)
        for fill in result.fills:
            self.ledger.record(fill)
        self.assertEqual(self.ledger.fill_count, 2)
        self.assertEqual(self.ledger.account("taker").position, 4)
        self.assertEqual(self.ledger.account("taker").fees_units, 804)
        book.verify_invariants()
        self.ledger.verify_invariants(201)

    def test_randomized_conservation(self):
        for seed in range(10):
            rng = random.Random(seed)
            ledger = ExecutionLedger({"maker": 10000*S, "taker": 10000*S}, FeeSchedule(1, 3))
            for i in range(1, 501):
                f = event(i, rng.choice(list(Side)), rng.randrange(50, 150), rng.randrange(1, 8))
                ledger.record(f)
                ledger.verify_invariants(rng.randrange(100, 301))
            self.assertEqual(ledger.fill_count, 500)

    def test_drawdown(self):
        tracker = DrawdownTracker(100)
        self.assertEqual([tracker.update(x) for x in (120, 110, 90, 150, 140)], [0,10,30,0,10])
        self.assertEqual(tracker.max_drawdown_units, 30)
        self.assertEqual(tracker.peak_units, 150)
