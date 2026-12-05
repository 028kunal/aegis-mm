import unittest
from aegis_mm.timed_adapter import TimedQuoteSession
from aegis_mm.adapter import QuoteSession
from aegis_mm.online import OnlineAdaptive
from aegis_mm.simulator import Observation
from aegis_mm.domain import MarketSnapshot
from aegis_mm.ledger import MONEY_SCALE


def obs(i=0):
    return Observation(i,MarketSnapshot(i,100,104,12,8),102,0,100000*MONEY_SCALE,100000*MONEY_SCALE,0,0)

class TimedAdapterTests(unittest.TestCase):
    def make(self): return TimedQuoteSession(QuoteSession(OnlineAdaptive(),100000*MONEY_SCALE),max_age_ns=100)
    def test_fresh_and_boundary(self):
        s=self.make(); self.assertTrue(s.decide(obs(),received_ns=100,now_ns=200,cancel_confirmed=True).orders)
        self.assertIsNone(s.watchdog(now_ns=200))
    def test_stale_latched(self):
        s=self.make(); self.assertEqual(s.decide(obs(),received_ns=100,now_ns=201,cancel_confirmed=True).halt_reason,'market_data_timeout')
        self.assertFalse(s.decide(obs(),received_ns=202,now_ns=202,cancel_confirmed=True).orders)
    def test_future_or_reversed_clock(self):
        s=self.make(); self.assertEqual(s.decide(obs(),received_ns=10,now_ns=9,cancel_confirmed=True).halt_reason,'invalid_local_clock')
        s=self.make(); s.decide(obs(),received_ns=10,now_ns=20,cancel_confirmed=True)
        self.assertEqual(s.watchdog(now_ns=19),'invalid_local_clock')
    def test_silence(self):
        s=self.make(); s.decide(obs(),received_ns=10,now_ns=20,cancel_confirmed=True)
        self.assertEqual(s.watchdog(now_ns=111),'market_data_timeout')
        self.assertEqual(self.make().watchdog(now_ns=0),'market_data_timeout')
    def test_cancel_confirmation(self):
        s=self.make(); self.assertEqual(s.decide(obs(),received_ns=10,now_ns=20,cancel_confirmed=False).halt_reason,'unconfirmed_cancellation')
