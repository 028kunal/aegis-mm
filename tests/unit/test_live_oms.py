from dataclasses import replace
import unittest

from aegis_mm.domain import MarketSnapshot, OrderIntent, Side
from aegis_mm.live.oms import OMS, Limits, Report, Kind, State
from aegis_mm.ledger import MONEY_SCALE


class LiveOMS(unittest.TestCase):
    def setUp(self):
        self.oms = OMS('test', 1000*MONEY_SCALE, Limits(position=5, order_quantity=5))
        self.oms.market(MarketSnapshot(10, 99, 101, 10, 10), 100, 100)

    def buy(self, q=2):
        return self.oms.submit(OrderIntent(Side.BUY, 99, q), 101)

    def sell(self, q=1, price=101, now=102):
        return self.oms.submit(OrderIntent(Side.SELL, price, q), now)

    def report(self, o, kind, cumulative=0, event='e1', venue='v1', **kw):
        return Report(event, o.client_id, venue, kind, cumulative, **kw)

    def fill(self, o, cum=1, q=1, event='f1', execution='x1', venue='v1', price=99, fee=99):
        return self.report(o, Kind.FILL, cum, event, venue, quantity=q, price_ticks=price, fee_units=fee, execution_id=execution)

    def test_buy_reservation_before_ack(self):
        o=self.buy(5)
        self.assertEqual(o.state,State.SENT)
        self.assertEqual(self.oms.reservations()[1],5)
        with self.assertRaises(ValueError): self.buy(1)

    def test_unfunded_buy(self):
        oms=OMS('small', 99*MONEY_SCALE)
        oms.market(MarketSnapshot(1,99,101,1,1),1,1)
        with self.assertRaisesRegex(ValueError,'buy_reservation'): oms.submit(OrderIntent(Side.BUY,99,1),2)

    def test_naked_short(self):
        with self.assertRaisesRegex(ValueError,'sell_reservation'): self.sell()

    def test_stale_data_halts(self):
        self.assertEqual(self.oms.watchdog(100+100_000_001),'stale_market')
        with self.assertRaises(ValueError): self.oms.submit(OrderIntent(Side.BUY,99,1),100+100_000_002)

    def test_gap_halts(self):
        with self.assertRaisesRegex(ValueError,'gap'): self.oms.market(MarketSnapshot(12,99,101,1,1),101,101)
        self.assertIsNotNone(self.oms.halt_reason)

    def test_clock_reversal(self):
        with self.assertRaisesRegex(ValueError,'clock_reversal'): self.oms.watchdog(99)

    def test_post_only(self):
        with self.assertRaisesRegex(ValueError,'not_passive'): self.oms.submit(OrderIntent(Side.BUY,101,1),101)

    def test_fill_before_ack_and_exact_cash(self):
        o=self.buy()
        self.assertTrue(self.oms.apply(self.fill(o)))
        self.assertEqual(self.oms.position,1)
        self.assertEqual(self.oms.cash_units,901*MONEY_SCALE-99)
        self.oms.apply(self.report(o,Kind.ACK,1))
        self.assertEqual(self.oms.orders[0].state,State.PARTIAL)

    def test_duplicate_event_and_execution(self):
        o=self.buy(); f=self.fill(o)
        self.assertTrue(self.oms.apply(f)); self.assertFalse(self.oms.apply(f))
        self.assertFalse(self.oms.apply(replace(f,event_id='new')))
        self.assertEqual(self.oms.position,1)
        with self.assertRaisesRegex(ValueError,'conflicting_event'): self.oms.apply(replace(f,event_id='new',fee_units=100))

    def test_conflicting_execution(self):
        o=self.buy(); f=self.fill(o); self.oms.apply(f)
        with self.assertRaisesRegex(ValueError,'conflicting_execution'): self.oms.apply(replace(f,event_id='new',fee_units=100))
        self.assertEqual(self.oms.position,1)

    def test_cancel_race_and_release(self):
        o=self.buy(3); self.oms.apply(self.report(o,Kind.ACK)); self.oms.cancel(o.client_id)
        self.assertEqual(self.oms.reservations()[1],3)
        self.oms.apply(self.fill(o))
        self.assertEqual(self.oms.orders[0].state,State.CANCEL_PENDING)
        self.oms.apply(self.report(o,Kind.CANCELED,1,'c1'))
        self.assertEqual(self.oms.reservations()[1],0)
        self.assertEqual(self.oms.position,1)

    def test_cancel_ack_with_missing_fill(self):
        o=self.buy(); self.oms.cancel(o.client_id)
        with self.assertRaisesRegex(ValueError,'unreconciled'): self.oms.apply(self.report(o,Kind.CANCELED,1))
        self.assertEqual(self.oms.reservations()[1],2)

    def test_ambiguous_timeout_never_releases(self):
        o=self.buy(); self.oms.timeout(o.client_id)
        self.assertEqual(self.oms.orders[0].state,State.UNKNOWN)
        self.assertEqual(self.oms.reservations()[1],2)
        self.oms.apply(self.report(o,Kind.ACK))
        self.assertEqual(self.oms.orders[0].state,State.LIVE)
        with self.assertRaisesRegex(ValueError,'halted'): self.buy()
        self.oms.cancel(o.client_id)

    def test_cancel_reject_requires_reconcile(self):
        o=self.buy(); self.oms.cancel(o.client_id)
        self.oms.apply(self.report(o,Kind.CANCEL_REJECTED))
        self.assertEqual(self.oms.orders[0].state,State.UNKNOWN)
        self.assertEqual(self.oms.reservations()[1],2)
        with self.assertRaises(ValueError): self.oms.cancel(o.client_id)

    def test_fill_terminal_and_late_ack(self):
        o=self.buy(1); self.oms.apply(self.fill(o)); self.oms.apply(self.report(o,Kind.ACK,1))
        self.assertEqual(self.oms.orders[0].state,State.FILLED)
        self.assertEqual(self.oms.reservations()[1],0)

    def test_reject_releases(self):
        o=self.buy(); self.oms.apply(self.report(o,Kind.REJECTED))
        self.assertEqual(self.oms.reservations()[1],0)
        self.assertEqual(self.oms.orders[0].state,State.REJECTED)

    def test_reject_after_ack_halts(self):
        o=self.buy(); self.oms.apply(self.report(o,Kind.ACK))
        with self.assertRaisesRegex(ValueError,'inconsistent_rejection'): self.oms.apply(self.report(o,Kind.REJECTED,0,'r2'))

    def test_overfill_halts_without_mutation(self):
        o=self.buy(1)
        with self.assertRaisesRegex(ValueError,'unreconciled_fill'): self.oms.apply(self.fill(o,2,2))
        self.assertEqual(self.oms.position,0)

    def test_venue_id_collision(self):
        a=self.buy(); b=self.buy(); self.oms.apply(self.report(a,Kind.ACK))
        with self.assertRaisesRegex(ValueError,'conflicting_venue'): self.oms.apply(self.report(b,Kind.ACK,event='e2'))

    def test_fee_overrun_accounts_and_halts(self):
        o=self.buy(1); self.oms.apply(self.fill(o,fee=1000))
        self.assertEqual(self.oms.fees_units,1000)
        self.assertEqual(self.oms.position,1)
        self.assertEqual(self.oms.halt_reason,'fee_ceiling_exceeded')

    def test_round_trip_exact_and_no_double_sell(self):
        o=self.buy(1); self.oms.apply(self.fill(o)); s=self.sell()
        with self.assertRaises(ValueError): self.sell()
        self.oms.apply(self.fill(s,event='f2',execution='x2',venue='v2',price=101,fee=101))
        self.assertEqual(self.oms.position,0)
        self.assertEqual(self.oms.cash_units,1002*MONEY_SCALE-200)

    def test_self_cross(self):
        o=self.buy(2); self.oms.apply(self.fill(o));
        # Market moved; older buy at 99 is still reserved.
        self.oms.market(MarketSnapshot(11,97,100,1,1),102,102)
        with self.assertRaisesRegex(ValueError,'self_cross'): self.sell(price=99,now=103)

    def test_drawdown_latches(self):
        oms=OMS('drawdown',1000*MONEY_SCALE,Limits(max_drawdown_units=100))
        oms.market(MarketSnapshot(1,99,101,1,1),1,1)
        o=oms.submit(OrderIntent(Side.BUY,99,1),2)
        oms.apply(self.fill(o))
        oms.market(MarketSnapshot(2,98,100,1,1),3,3)
        self.assertEqual(oms.halt_reason,'drawdown_limit')

    def test_report_cap_halts_but_accepts_fills(self):
        oms=OMS('cap',1000*MONEY_SCALE,Limits(max_reports=1)); oms.market(MarketSnapshot(1,99,101,1,1),1,1)
        o=oms.submit(OrderIntent(Side.BUY,99,1),2); oms.apply(self.report(o,Kind.ACK))
        self.assertEqual(oms.halt_reason,'report_capacity'); self.assertTrue(oms.apply(self.fill(o)))
        self.assertEqual(oms.position,1)
