import unittest
from aegis_mm.domain import MarketSnapshot,OrderIntent,Side
from aegis_mm.ledger import MONEY_SCALE
from aegis_mm.live.oms import OMS
from aegis_mm.live.mock import MockVenue,MockSession,MockLink,Outcome
from aegis_mm.live.monitor import inspect_session,LatencySamples

class MonitorTests(unittest.TestCase):
    def setUp(self):
        self.oms=OMS('monitor',10000*MONEY_SCALE)
        self.venue=MockVenue(self.oms.cash_units)
        self.session=MockSession(self.oms,MockLink(self.venue))
        self.session.market(MarketSnapshot(1,99,101,20,20),1)
    def buy(self,outcome=Outcome.NORMAL):
        return self.session.submit(OrderIntent(Side.BUY,98,2),2,outcome)
    def test_empty(self):
        self.assertTrue(inspect_session(self.session)['shutdown_clean'])
    def test_pending(self):
        self.buy(); x=inspect_session(self.session)
        self.assertEqual(x['pending_commands'],1)
        self.assertFalse(x['shutdown_clean']); self.assertIsNone(self.oms.halt_reason)
    def test_open_reconciled_not_clean(self):
        self.buy(); self.session.advance(22)
        x=inspect_session(self.session)
        self.assertTrue(x['reconciled']);self.assertFalse(x['shutdown_clean'])
        self.assertEqual(x['venue_open'],1)
    def test_cancel_clean(self):
        cid=self.buy();self.session.advance(22)
        self.session.cancel(cid,23);self.session.advance(43)
        self.assertTrue(inspect_session(self.session)['shutdown_clean'])
    def test_flat_is_separate(self):
        cid=self.buy(); self.session.fill(cid,2,23);self.session.advance(33)
        x=inspect_session(self.session)
        self.assertTrue(x['shutdown_clean']);self.assertFalse(x['flat'])
    def test_lost_order_unknown(self):
        self.buy(Outcome.LOST_BEFORE);x=inspect_session(self.session)
        self.assertEqual(x['unknown'],1);self.assertGreater(x['reserved_cash'],0)
        self.assertFalse(x['shutdown_clean']);self.assertFalse(x['reconciled'])
    def test_disconnect_lost_cancel(self):
        cid=self.buy();self.session.advance(22);self.session.disconnect(23)
        self.session.cancel(cid,24);self.session.reconnect(25);self.session.advance(50)
        x=inspect_session(self.session)
        self.assertEqual(x['venue_open'],1);self.assertEqual(x['unknown'],1)
        self.assertFalse(x['shutdown_clean']);self.assertTrue(x['funding_ok'])
    def test_mismatch_read_only(self):
        self.venue.cash_units+=1
        self.assertFalse(inspect_session(self.session)['reconciled'])
        self.assertIsNone(self.oms.halt_reason)
    def test_percentiles(self):
        s=LatencySamples(100)
        for n in range(1,101):s.add(n)
        self.assertEqual(s.summary(),dict(count=100,p50_ns=50,p95_ns=95,p99_ns=99,p999_ns=100,max_ns=100))
    def test_sample_capacity(self):
        s=LatencySamples(1)
        with self.assertRaises(ValueError):s.summary()
        with self.assertRaises(ValueError):s.add(-1)
        s.add(0)
        with self.assertRaises(ValueError):s.add(1)

if __name__=='__main__':unittest.main()
