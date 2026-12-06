from contextlib import closing
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from aegis_mm.domain import MarketSnapshot, OrderIntent, Side
from aegis_mm.ledger import MONEY_SCALE
from aegis_mm.live.journal import DurableOMS
from aegis_mm.live.mock import MockLink, MockSession, MockVenue, Outcome
from aegis_mm.live.oms import Kind, Report, State


class JournalTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name)/'session.sqlite'
        self.o = DurableOMS.create(self.path,'recover',1000*MONEY_SCALE)
        self.addCleanup(lambda: self.o.close())
        self.v = MockVenue(1000*MONEY_SCALE)
        self.link = MockLink(self.v,10,10)
        self.s = MockSession(self.o,self.link,50)
        self.s.market(MarketSnapshot(1,99,101,10,10),1)

    def buy(self,q=2,outcome=Outcome.NORMAL):
        return self.s.submit(OrderIntent(Side.BUY,99,q),2,outcome)

    def restart(self):
        self.o.close()
        self.o = DurableOMS.recover(self.path)
        self.link.cursor = 0
        self.s = MockSession(self.o,self.link,50)

    def test_recover_filled_and_duplicate_reports(self):
        c=self.buy(1); self.s.fill(c,1,13); self.s.advance(23)
        self.restart(); self.s.advance(24)
        self.assertEqual(self.o.position,1)
        self.assertEqual(self.o.cash_units,901*MONEY_SCALE-99)
        self.assertTrue(all(self.s.compare().values()))
        self.assertEqual(self.o.halt_reason,'restart_reconciliation_required')
        with self.assertRaisesRegex(ValueError,'halted'):
            self.s.submit(OrderIntent(Side.BUY,99,1),25)

    def test_crash_before_send_retains_reservation(self):
        o=self.o.submit(OrderIntent(Side.BUY,99,2),2)
        self.restart(); self.s.advance(23)
        self.assertEqual(self.o.orders[0].client_id,o.client_id)
        self.assertEqual(self.o.orders[0].state,State.SENT)
        self.assertEqual(self.o.reservations()[1],2)
        self.assertFalse(self.s.compare()['orders'])
        self.assertFalse(self.v.orders)

    def test_crash_after_send_before_ack(self):
        self.buy(); self.restart(); self.s.advance(22)
        self.assertEqual(len(self.v.orders),1)
        self.assertEqual(self.o.orders[0].state,State.LIVE)
        self.assertTrue(all(self.s.compare().values()))

    def test_fill_and_cancel_during_restart(self):
        c=self.buy(3); self.s.advance(22); self.s.cancel(c,23)
        self.restart(); self.s.fill(c,1,30); self.s.advance(43)
        self.assertEqual(self.o.position,1)
        self.assertEqual(self.o.orders[0].state,State.CANCELED)
        self.assertEqual(self.o.reservations(),(0,0,0))
        self.assertTrue(all(self.s.compare().values()))

    def test_lost_before_never_fabricates_rejection(self):
        self.buy(outcome=Outcome.LOST_BEFORE); self.restart(); self.s.advance(50)
        self.assertEqual(self.o.orders[0].state,State.UNKNOWN)
        self.assertEqual(self.o.reservations()[1],2)
        self.assertFalse(self.s.compare()['orders'])

    def test_recover_cancel_all(self):
        c=self.buy(); self.s.advance(22); self.restart(); self.s.advance(23)
        self.s.cancel_all(24); self.s.advance(44)
        self.assertEqual(self.o.orders[0].state,State.CANCELED)
        self.assertTrue(all(self.s.compare().values()))

    def test_rejected_intent_replay(self):
        with self.assertRaises(ValueError): self.o.submit(OrderIntent(Side.SELL,101,1),2)
        self.buy(); self.restart(); self.s.advance(22)
        self.assertEqual(self.o.orders[0].client_id,'recover-1')
        self.assertTrue(all(self.s.compare().values()))

    def test_conflicting_report_halt_replays(self):
        c=self.buy(); self.s.advance(22)
        with self.assertRaises(ValueError): self.o.apply(Report('bad',c,'venue-1',Kind.FILL,3,3,99,0,'bad-exec'))
        reason=self.o.halt_reason
        self.restart()
        self.assertEqual(self.o.halt_reason,reason)
        self.assertEqual(self.o.position,0)
        self.assertEqual(self.o.reservations()[1],2)

    def test_clock_and_risk_state_replayed(self):
        self.o.watchdog(10)
        self.restart()
        with self.assertRaisesRegex(ValueError,'clock_reversal'): self.o.watchdog(9)
        self.assertIsNotNone(self.o.halt_reason)

    def test_single_owner(self):
        with self.assertRaises(sqlite3.OperationalError): DurableOMS.recover(self.path)
        self.restart()
        with self.assertRaises(sqlite3.OperationalError): DurableOMS.recover(self.path)

    def test_no_overwrite_existing(self):
        self.o.close()
        with self.assertRaises(FileExistsError): DurableOMS.create(self.path,'other',10)
        self.restart(); self.assertEqual(self.o.cash_units,1000*MONEY_SCALE)

    def test_corruption(self):
        self.o.close()
        with closing(sqlite3.connect(self.path)) as db:
            db.execute("UPDATE events SET payload='{}' WHERE seq=2")
            db.commit()
        with self.assertRaisesRegex(ValueError,'chain mismatch'): DurableOMS.recover(self.path)

    def test_truncation_detected(self):
        self.o.close()
        with closing(sqlite3.connect(self.path)) as db:
            db.execute('DELETE FROM events WHERE seq=(SELECT MAX(seq) FROM events)')
            db.commit()
        with self.assertRaisesRegex(ValueError,'head mismatch'): DurableOMS.recover(self.path)

    def test_storage_failure_blocks_transport(self):
        with patch.object(self.o._journal,'append',side_effect=OSError('disk fault')):
            with self.assertRaises(OSError): self.buy()
        self.assertEqual(self.o.halt_reason,'journal_write_failure')
        self.assertFalse(self.v.orders)
        with self.assertRaises(RuntimeError): self.o.submit(OrderIntent(Side.BUY,99,1),3)

    def test_crash_after_commit_before_dispatch(self):
        self.o.close()
        # Deliberately terminate the process immediately after durable append,
        # before applying the submit intent to memory or sending anything.
        code='''import os,sys
from aegis_mm.live.journal import DurableOMS
from aegis_mm.domain import OrderIntent, Side
x=DurableOMS.recover(sys.argv[1])
# Use a new session for an unhalted write-ahead command.
x.close()
x=DurableOMS.create(sys.argv[2],'crash',10000000)
from aegis_mm.domain import MarketSnapshot
x.market(MarketSnapshot(1,99,101,10,10),1,1)
append=x._journal.append
def crash(event):
    append(event)
    os._exit(37)
x._journal.append=crash
x.submit(OrderIntent(Side.BUY,99,2),2)
'''
        path=self.path.with_name('crash.sqlite')
        env=dict(os.environ, PYTHONPATH=str(Path(__file__).resolve().parents[2]/'src'))
        r=subprocess.run([sys.executable,'-c',code,str(self.path),str(path)],env=env,timeout=10)
        self.assertEqual(r.returncode,37)
        with DurableOMS.recover(path) as recovered:
            self.assertEqual(recovered.orders[0].state,State.SENT)
            self.assertEqual(recovered.reservations()[1],2)
            self.assertEqual(recovered.halt_reason,'restart_reconciliation_required')

    def test_recovery_is_repeatable(self):
        self.buy(); self.s.advance(22); self.restart(); self.s.advance(23)
        before=(self.o.orders,self.o.cash_units,self.o.reservations(),self.o.halt_reason)
        self.restart(); self.s.advance(24)
        self.assertEqual(before,(self.o.orders,self.o.cash_units,self.o.reservations(),self.o.halt_reason))


if __name__=='__main__': unittest.main()
