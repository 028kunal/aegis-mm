import random
import unittest

from aegis_mm.domain import OrderIntent, Side
from aegis_mm.order_book import OrderBook

B, S = Side.BUY, Side.SELL


class OrderBookTests(unittest.TestCase):
    def setUp(self):
        self.book = OrderBook()

    def submit(self, owner, side, price, qty, **flags):
        return self.book.submit(owner, OrderIntent(side, price, qty), **flags)

    def test_best_prices_and_aggregated_depth(self):
        self.submit('a', B, 98, 2)
        self.submit('b', B, 99, 3)
        self.submit('c', B, 99, 4)
        self.submit('d', S, 101, 5)
        snap = self.book.snapshot()
        self.assertEqual((snap.best_bid, snap.bid_size, snap.best_ask, snap.ask_size), (99, 7, 101, 5))

    def test_price_time_priority_and_maker_price(self):
        self.submit('late_price', S, 103, 2)
        a = self.submit('first', S, 101, 3)
        b = self.submit('second', S, 101, 4)
        r = self.submit('taker', B, 105, 5)
        self.assertEqual([(f.maker_order_id, f.price_ticks, f.quantity) for f in r.fills],
                         [(a.order_id, 101, 3), (b.order_id, 101, 2)])
        self.assertEqual(self.book.snapshot().ask_size, 2)

    def test_bid_priority(self):
        self.submit('a', B, 99, 2)
        self.submit('b', B, 100, 3)
        r = self.submit('c', S, 98, 4)
        self.assertEqual([(f.price_ticks, f.quantity) for f in r.fills], [(100, 3), (99, 1)])

    def test_partial_fill_then_rest(self):
        self.submit('a', S, 101, 2)
        r = self.submit('b', B, 101, 5)
        self.assertEqual((r.resting, r.cancelled, r.fills[0].quantity), (3, 0, 2))
        self.assertEqual(self.book.snapshot().best_bid, 101)

    def test_limit_not_exceeded(self):
        self.submit('a', S, 102, 2)
        r = self.submit('b', B, 101, 5)
        self.assertEqual((r.fills, r.resting), ((), 5))

    def test_cancel_authorization_and_idempotency(self):
        a = self.submit('a', B, 99, 3)
        self.assertFalse(self.book.cancel('b', a.order_id))
        self.assertTrue(self.book.cancel('a', a.order_id))
        self.assertFalse(self.book.cancel('a', a.order_id))
        self.assertIsNone(self.book.snapshot().best_bid)

    def test_cancel_preserves_fifo(self):
        a = self.submit('a', S, 101, 3)
        b = self.submit('b', S, 101, 3)
        self.book.cancel('a', a.order_id)
        r = self.submit('c', B, 101, 1)
        self.assertEqual(r.fills[0].maker_order_id, b.order_id)

    def test_post_only_rejects_crossing(self):
        self.submit('a', S, 101, 2)
        r = self.submit('b', B, 101, 5, post_only=True)
        self.assertEqual((r.reason, r.cancelled, r.fills), ('post_only_would_cross', 5, ()))
        self.assertEqual(self.book.snapshot().ask_size, 2)

    def test_post_only_can_rest(self):
        self.submit('a', S, 101, 2)
        r = self.submit('b', B, 100, 5, post_only=True)
        self.assertEqual(r.resting, 5)

    def test_ioc_remainder(self):
        self.submit('a', S, 101, 2)
        r = self.submit('b', B, 101, 5, ioc=True)
        self.assertEqual((r.resting, r.cancelled), (0, 3))
        self.assertEqual(len(self.book.active_orders()), 0)

    def test_ioc_empty(self):
        r = self.submit('a', B, 101, 5, ioc=True)
        self.assertEqual((r.resting, r.cancelled), (0, 5))

    def test_self_trade_prevention_after_external_fill(self):
        self.submit('b', S, 100, 2)
        self.submit('a', S, 101, 3)
        r = self.submit('a', B, 102, 5)
        self.assertEqual((r.reason, r.cancelled, r.resting), ('self_trade_prevented', 3, 0))
        self.assertEqual(len(r.fills), 1)
        self.assertNotEqual(r.fills[0].maker, r.fills[0].taker)
        self.assertEqual(self.book.snapshot().ask_size, 3)

    def test_invalid_input_no_mutation(self):
        for owner, flags in [('', {}), ('a', {'ioc': True, 'post_only': True}), ('a', {'ioc': 1})]:
            with self.assertRaises(ValueError):
                self.submit(owner, B, 99, 1, **flags)
        self.assertEqual(self.book.snapshot().sequence, 0)

    def test_cancellation_churn(self):
        self.submit('anchor', B, 100, 1)
        for _ in range(1000):
            r = self.submit('churn', B, 98, 1)
            self.book.cancel('churn', r.order_id)
        self.assertLessEqual(len(self.book._heaps[B]), 66)
        self.book.verify_invariants()

    def test_randomized_conservation_and_unique_fills(self):
        for seed in range(12):
            rng = random.Random(seed)
            self.book = OrderBook()
            original, executed, cancelled, fill_ids = {}, {}, {}, set()
            for _ in range(600):
                live = self.book.active_orders()
                if live and rng.random() < .27:
                    o = rng.choice(live)
                    self.assertTrue(self.book.cancel(o.owner, o.order_id))
                    cancelled[o.order_id] += o.remaining
                else:
                    qty = rng.randint(1, 15)
                    r = self.submit(str(rng.randrange(5)), rng.choice([B, S]), rng.randint(95, 105), qty,
                                    ioc=rng.random() < .2)
                    original[r.order_id] = qty
                    executed[r.order_id] = 0
                    cancelled[r.order_id] = r.cancelled
                    self.assertEqual(qty, r.resting + r.cancelled + sum(f.quantity for f in r.fills))
                    for f in r.fills:
                        self.assertNotIn(f.fill_id, fill_ids)
                        fill_ids.add(f.fill_id)
                        self.assertNotEqual(f.maker, f.taker)
                        executed[f.maker_order_id] += f.quantity
                        executed[f.taker_order_id] += f.quantity
                self.book.verify_invariants()
                for o in self.book.active_orders():
                    self.assertEqual(original[o.order_id], executed[o.order_id] + cancelled[o.order_id] + o.remaining)
            remaining = {o.order_id: o.remaining for o in self.book.active_orders()}
            for oid, qty in original.items():
                self.assertEqual(qty, executed[oid] + cancelled[oid] + remaining.get(oid, 0))


if __name__ == '__main__':
    unittest.main()
