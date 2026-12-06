import unittest
from aegis_mm.domain import MarketSnapshot, OrderIntent, Side
from aegis_mm.ledger import MONEY_SCALE
from aegis_mm.live.oms import OMS, State
from aegis_mm.live.mock import MockVenue, MockLink, MockSession, Outcome


class MockTests(unittest.TestCase):
    def setUp(self):
        self.v=MockVenue(1000*MONEY_SCALE)
        self.o=OMS('mock',1000*MONEY_SCALE)
        self.link=MockLink(self.v,10,10)
        self.s=MockSession(self.o,self.link,50)
        self.s.market(MarketSnapshot(1,99,101,10,10),1)

    def buy(self,q=2,now=2,outcome=Outcome.NORMAL):
        return self.s.submit(OrderIntent(Side.BUY,99,q),now,outcome)

    def test_delays(self):
        self.buy(); self.s.advance(11); self.assertFalse(self.v.orders)
        self.s.advance(12); self.assertEqual(self.o.orders[0].state,State.SENT)
        self.s.advance(22); self.assertEqual(self.o.orders[0].state,State.LIVE)
        self.assertTrue(all(self.s.compare().values()))

    def test_round_trip(self):
        c=self.buy(1); self.s.fill(c,1,13); self.s.advance(23)
        d=self.s.submit(OrderIntent(Side.SELL,101,1),24)
        self.s.fill(d,1,35); self.s.advance(45)
        self.assertEqual(self.o.cash_units,1002*MONEY_SCALE-200)
        self.assertTrue(all(self.s.compare().values()))

    def test_cancel_race(self):
        c=self.buy(3); self.s.advance(22); self.s.cancel(c,23)
        self.s.fill(c,1,30); self.s.advance(40)
        self.assertEqual(self.o.orders[0].state,State.CANCEL_PENDING)
        self.assertEqual(self.o.reservations()[1],2)
        self.s.advance(43); self.assertEqual(self.o.orders[0].state,State.CANCELED)
        self.assertTrue(all(self.s.compare().values()))

    def test_timeout_before_acceptance(self):
        self.buy(outcome=Outcome.LOST_BEFORE); self.s.advance(100)
        self.assertEqual(self.o.orders[0].state,State.UNKNOWN)
        self.assertEqual(self.o.reservations()[1],2)
        self.assertFalse(self.s.compare()['orders'])
        self.assertFalse(self.v.orders)

    def test_timeout_after_acceptance(self):
        self.buy(outcome=Outcome.LOST_AFTER); self.s.advance(22)
        self.assertEqual(self.o.orders[0].state,State.LIVE)
        self.assertTrue(all(self.s.compare().values()))
        with self.assertRaisesRegex(ValueError,'halted'): self.buy(now=23)
        self.assertEqual(len(self.v.orders),1)

    def test_delayed_ack_watchdog(self):
        self.link.report_ns=100; self.buy(); self.s.advance(52)
        self.assertEqual(self.o.orders[0].state,State.UNKNOWN)
        self.s.advance(112); self.assertEqual(self.o.orders[0].state,State.LIVE)
        self.assertIsNotNone(self.o.halt_reason)

    def test_disconnect_fill_reconnect(self):
        c=self.buy(); self.s.advance(22); self.s.disconnect(23)
        self.s.fill(c,1,24); self.s.advance(40)
        self.assertEqual(self.o.position,0)
        self.s.reconnect(41); self.assertEqual(self.o.position,1)
        self.assertTrue(all(self.s.compare().values()))
        with self.assertRaises(ValueError): self.buy(now=42)

    def test_disconnect_pending_command(self):
        c=self.buy(); self.s.disconnect(3); self.s.fill(c,1,13)
        self.s.reconnect(24); self.assertEqual(self.o.position,1)
        self.assertTrue(all(self.s.compare().values()))

    def test_kill_cancel_all(self):
        self.buy(); self.buy(now=3); self.s.advance(23)
        self.s.cancel_all(24); self.s.advance(44)
        self.assertEqual(self.o.reservations(),(0,0,0))
        self.assertTrue(all(self.s.compare().values()))
        with self.assertRaises(ValueError): self.buy(now=45)

    def test_arrival_rejection(self):
        self.buy(); self.s.market(MarketSnapshot(2,97,99,1,1),3)
        self.s.advance(22); self.assertEqual(self.o.orders[0].state,State.REJECTED)
        self.assertEqual(self.o.reservations(),(0,0,0))
        self.assertTrue(all(self.s.compare().values()))

    def test_replay_dedup(self):
        c=self.buy(); self.s.fill(c,1,13); self.s.advance(23)
        self.link.cursor=0; self.s.advance(24)
        self.assertEqual(self.o.position,1)
        self.assertTrue(all(self.s.compare().values()))

    def test_invalid_fill(self):
        c=self.buy(); self.s.advance(22)
        with self.assertRaises(ValueError): self.s.fill(c,3,23)
        with self.assertRaises(ValueError): self.s.fill(c,1,24,100)
        self.assertEqual(self.v.position,0)

    def test_cancel_lost_after(self):
        c=self.buy(); self.s.advance(22); self.s.cancel(c,23,Outcome.LOST_AFTER)
        self.assertEqual(self.o.reservations()[1],2)
        self.s.advance(43); self.assertEqual(self.o.reservations()[1],0)
        self.assertIsNotNone(self.o.halt_reason)
        self.assertTrue(all(self.s.compare().values()))

    def test_cancel_lost_before(self):
        c=self.buy(); self.s.advance(22); self.s.cancel(c,23,Outcome.LOST_BEFORE)
        self.s.advance(100); self.assertEqual(self.o.reservations()[1],2)
        self.assertFalse(self.s.compare()['orders'])

    def test_mismatch_latches(self):
        self.v.cash_units+=1
        self.assertFalse(self.s.compare()['cash'])
        self.assertEqual(self.o.halt_reason,'reconciliation_mismatch')

    def test_large_clock_jump_preserves_timeout(self):
        self.link.report_ns=100; self.buy(); self.s.advance(112)
        self.assertEqual(self.o.orders[0].state,State.LIVE)
        self.assertEqual(self.o.halt_reason,'ambiguous_order_outcome')

    def test_ack_at_deadline(self):
        self.link.report_ns=40; self.buy(); self.s.advance(52)
        self.assertEqual(self.o.orders[0].state,State.LIVE)
        self.assertIsNone(self.o.halt_reason)

    def test_cancel_ack_late_after_partial_fill(self):
        c=self.buy(); self.s.advance(22); self.link.report_ns=100
        self.s.cancel(c,23); self.s.fill(c,1,30); self.s.advance(143)
        self.assertEqual(self.o.orders[0].state,State.CANCELED)
        self.assertEqual(self.o.position,1)
        self.assertEqual(self.o.halt_reason,'ambiguous_order_outcome')
        self.assertTrue(all(self.s.compare().values()))
