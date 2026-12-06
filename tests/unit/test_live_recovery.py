import tempfile
from pathlib import Path
import unittest
from unittest.mock import patch
from aegis_mm.domain import MarketSnapshot, OrderIntent, Side
from aegis_mm.ledger import MONEY_SCALE
from aegis_mm.live.journal import DurableOMS
from aegis_mm.live.mock import MockVenue, MockSession, MockLink, Outcome
from aegis_mm.live.monitor import inspect_session
from aegis_mm.live.oms import State, Kind, Report
from aegis_mm.live.recovery import recover_shutdown


class RecoveryTests(unittest.TestCase):
    def setUp(self):
        t=tempfile.TemporaryDirectory(); self.addCleanup(t.cleanup)
        self.path=Path(t.name)/'session.db'
        self.o=DurableOMS.create(self.path,'recover',1000*MONEY_SCALE)
        self.addCleanup(lambda:self.o.close())
        self.v=MockVenue(self.o.cash_units)
        self.l=MockLink(self.v)
        self.s=MockSession(self.o,self.l,50)
        self.s.market(MarketSnapshot(1,99,101,10,10),1)

    def buy(self,outcome=Outcome.NORMAL):
        return self.s.submit(OrderIntent(Side.BUY,99,2),2,outcome)

    def restart(self):
        self.o.close(); self.o=DurableOMS.recover(self.path)
        self.l.cursor=0; self.s=MockSession(self.o,self.l,50)

    def clean(self,flat=True):
        snap=inspect_session(self.s)
        self.assertTrue(snap['shutdown_clean']); self.assertEqual(snap['flat'],flat)
        self.assertIsNotNone(self.o.halt_reason)
        self.assertEqual(self.o.reservations(),(0,0,0))
        with self.assertRaises(ValueError):self.s.submit(OrderIntent(Side.BUY,99,1),self.l.now)

    def test_lost_before(self):
        c=self.buy(Outcome.LOST_BEFORE)
        self.assertGreater(self.o.reservations()[0],0)
        self.assertEqual(recover_shutdown(self.s,3)['absent'],(c,))
        self.assertEqual(self.o.orders[0].state,State.ABSENT)
        self.assertIsNone(self.o.orders[0].venue_id)
        self.assertEqual(len(self.v.reports),0)
        self.clean(); self.restart(); self.s.advance(4); self.clean()
        self.assertEqual(self.o.orders[0].state,State.ABSENT)
        self.assertTrue(all(self.s.compare().values()))

    def test_pending_command_blocks(self):
        self.buy(Outcome.LOST_AFTER)
        self.assertFalse(recover_shutdown(self.s,3)['accepted'])
        self.assertGreater(self.o.reservations()[0],0)
        self.assertFalse(recover_shutdown(self.s,12)['accepted']) # ACK not delivered
        self.assertEqual(len(recover_shutdown(self.s,22)['cancellations']),1)
        self.s.advance(42); self.clean()
        self.assertEqual(len(self.v.orders),1)

    def test_lost_cancel(self):
        c=self.buy(); self.s.advance(22); self.s.disconnect(23)
        self.s.cancel(c,24); self.s.reconnect(25)
        self.assertFalse(inspect_session(self.s)['shutdown_clean'])
        self.assertEqual(recover_shutdown(self.s,26)['cancellations'],(c,))
        self.assertFalse(inspect_session(self.s)['shutdown_clean'])
        self.assertFalse(recover_shutdown(self.s,27)['accepted'])
        self.s.advance(46); self.clean()
        self.restart(); self.s.advance(47); self.clean()
        self.assertEqual(recover_shutdown(self.s,47)['cancellations'],())

    def test_retry_lost_again(self):
        c=self.buy(); self.s.advance(22); self.s.cancel(c,23,Outcome.LOST_BEFORE)
        recover_shutdown(self.s,24,outcome=Outcome.LOST_BEFORE)
        self.assertGreater(self.o.reservations()[0],0)
        self.assertFalse(inspect_session(self.s)['shutdown_clean'])
        recover_shutdown(self.s,25); self.s.advance(45); self.clean()

    def test_fill_race(self):
        c=self.buy(); self.s.advance(22); self.s.cancel(c,23,Outcome.LOST_BEFORE)
        recover_shutdown(self.s,24); self.s.fill(c,1,25); self.s.advance(44)
        self.clean(flat=False); self.assertEqual(self.o.position,1)
        self.assertEqual(self.o.orders[0].filled,1)

    def test_full_fill_race(self):
        c=self.buy(); self.s.advance(22); self.s.cancel(c,23,Outcome.LOST_BEFORE)
        recover_shutdown(self.s,24); self.s.fill(c,2,25); self.s.advance(44)
        self.clean(flat=False); self.assertEqual(self.o.orders[0].state,State.FILLED)

    def test_disconnected(self):
        self.buy(Outcome.LOST_BEFORE); self.s.disconnect(3)
        self.assertFalse(recover_shutdown(self.s,4)['accepted'])
        self.assertGreater(self.o.reservations()[0],0)
        self.s.reconnect(5); recover_shutdown(self.s,5); self.clean()

    def test_financial_mismatch(self):
        self.buy(Outcome.LOST_BEFORE); self.v.cash_units+=1
        self.assertEqual(recover_shutdown(self.s,3)['reason'],'financial_mismatch')
        self.assertGreater(self.o.reservations()[0],0)

    def test_no_recovery_without_halt(self):
        with self.assertRaises(ValueError): recover_shutdown(self.s,2)

    def test_crash_before_dispatch(self):
        c=self.o.submit(OrderIntent(Side.BUY,99,2),2).client_id
        self.restart(); self.assertEqual(recover_shutdown(self.s,3)['absent'],(c,)); self.clean()

    def test_crash_after_retry_commit(self):
        c=self.buy(); self.s.advance(22); self.s.cancel(c,23,Outcome.LOST_BEFORE)
        with patch.object(self.l,'send',side_effect=RuntimeError('crash before dispatch')):
            with self.assertRaises(RuntimeError):recover_shutdown(self.s,24)
        self.restart(); self.assertEqual(self.o.orders[0].state,State.CANCEL_PENDING)
        self.assertEqual(recover_shutdown(self.s,25)['cancellations'],(c,)); self.s.advance(45); self.clean()

    def test_conflicting_report_after_absence(self):
        c=self.buy(Outcome.LOST_BEFORE); recover_shutdown(self.s,3)
        with self.assertRaisesRegex(ValueError,'confirmed_mock_absence'):
            self.o.apply(Report('unexpected',c,'venue-1',Kind.ACK,0))
        self.assertEqual(self.o.orders[0].state,State.ABSENT)

    def test_storage_failure_blocks_retry(self):
        c=self.buy(); self.s.advance(22); self.s.cancel(c,23,Outcome.LOST_BEFORE)
        with patch.object(self.o._journal,'append',side_effect=OSError('disk fault')):
            with self.assertRaises(OSError):recover_shutdown(self.s,24)
        self.assertEqual(self.l.pending,0); self.assertEqual(self.v.orders[0].remaining,2)

    def test_known_order_disappearance_not_absence(self):
        c=self.buy(); self.s.advance(22); self.s.disconnect(23); self.s.reconnect(24)
        self.v._orders.pop(c)
        self.assertEqual(recover_shutdown(self.s,25)['reason'],'unproven_absence')
        self.assertGreater(self.o.reservations()[0],0)

    def test_unowned_order(self):
        from aegis_mm.live.oms import Order
        self.buy(Outcome.LOST_BEFORE)
        self.v.submit(3,Order('other-1',OrderIntent(Side.BUY,98,1)))
        # Unknown report must fail closed before any absent resolution.
        with self.assertRaises(ValueError):recover_shutdown(self.s,20)
        self.assertGreater(self.o.reservations()[0],0)

    def test_disconnected_empty_not_clean(self):
        self.s.disconnect(2)
        self.assertFalse(inspect_session(self.s)['shutdown_clean'])

if __name__=='__main__':unittest.main()
