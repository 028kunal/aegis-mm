import unittest

from aegis_mm.domain import MarketSnapshot, OrderIntent, Side


class DomainTests(unittest.TestCase):

    def test_valid_order(self):
        order = OrderIntent(Side.BUY, 100, 5)
        self.assertEqual(order.quantity, 5)

    def test_invalid_quantity(self):
        for quantity in (0, -1, 1.5, True):
            with self.subTest(quantity=quantity):
                with self.assertRaises(ValueError):
                    OrderIntent(Side.BUY, 100, quantity)

    def test_invalid_price(self):
        for price in (0, -1, 1.5, True):
            with self.subTest(price=price):
                with self.assertRaises(ValueError):
                    OrderIntent(Side.SELL, price, 1)

    def test_invalid_side(self):
        with self.assertRaises(ValueError):
            OrderIntent("UNKNOWN", 100, 1)

    def test_side_sign(self):
        self.assertEqual(Side.BUY.sign, 1)
        self.assertEqual(Side.SELL.sign, -1)

    def test_valid_market(self):
        market = MarketSnapshot(1, 99, 101, 10, 20)
        self.assertEqual(market.mid_ticks, 100)
        self.assertEqual(market.spread_ticks, 2)

    def test_crossed_market(self):
        with self.assertRaises(ValueError):
            MarketSnapshot(1, 102, 101, 10, 10)

    def test_locked_market(self):
        with self.assertRaises(ValueError):
            MarketSnapshot(1, 100, 100, 10, 10)

    def test_empty_market(self):
        market = MarketSnapshot(1, None, None, 0, 0)
        self.assertIsNone(market.mid_ticks)

    def test_one_sided_market(self):
        market = MarketSnapshot(1, 99, None, 10, 0)
        self.assertIsNone(market.spread_ticks)

    def test_inconsistent_depth(self):
        with self.assertRaises(ValueError):
            MarketSnapshot(1, None, 101, 10, 10)

    def test_negative_sequence(self):
        with self.assertRaises(ValueError):
            MarketSnapshot(-1, 99, 101, 10, 10)


if __name__ == "__main__":
    unittest.main()
