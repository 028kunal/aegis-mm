import unittest
from aegis_mm.domain import MarketSnapshot, Side
from aegis_mm.historical import Event
from aegis_mm.quote_value import calibrate, EmpiricalQuoteValue, Score, state
from aegis_mm.simulator import Observation
from aegis_mm.ledger import MONEY_SCALE


def ev(i,ms,kind=1,price=10000,direction=1,bid=100,ask=104):
    return Event(ms*1_000_000,kind,i,10,price,direction,MarketSnapshot(i,bid,ask,10,10))

class QuoteValueTests(unittest.TestCase):
    def test_strict_through_and_latency(self):
        es=(ev(0,0),ev(1,0,4,9900),ev(2,2,4,10000),ev(3,3,4,9900),ev(4,100))
        s=calibrate(es,fee_bps=1)[(None,Side.BUY,0)]
        self.assertEqual((s.opportunities,s.fills,s.net_units),(1,1,2*MONEY_SCALE-100))
    def test_expiry_and_incomplete_window(self):
        es=(ev(0,0),ev(1,100,4,9900),ev(2,101,4,9900))
        s=calibrate(es)[(None,Side.BUY,0)]; self.assertEqual((s.opportunities,s.fills),(1,0))
    def test_cross_cancels(self):
        es=(ev(0,0),ev(1,1,bid=98,ask=100),ev(2,2,4,9900),ev(3,100))
        self.assertEqual(calibrate(es)[(None,Side.BUY,0)].fills,0)
    def test_selection_and_limits(self):
        m=MarketSnapshot(0,100,104,10,10)
        scores={(state(m),Side.BUY,0):Score(100,20,100*MONEY_SCALE),(None,Side.SELL,0):Score(100,20,-1)}
        a=EmpiricalQuoteValue(scores); o=Observation(0,m,102,0,0,0,0,0)
        self.assertEqual([(q.side,q.price_ticks,q.quantity) for q in a.quote(o)],[(Side.BUY,100,2)])
        o=Observation(0,m,102,10,0,0,0,0); self.assertEqual(a.quote(o),())
    def test_no_support_no_trade(self):
        m=MarketSnapshot(0,100,104,10,10); a=EmpiricalQuoteValue({(None,Side.BUY,0):Score(100,1,100*MONEY_SCALE)})
        self.assertEqual(a.quote(Observation(0,m,102,0,0,0,0,0)),())
    def test_causal_training_boundary(self):
        prefix=(ev(0,0),ev(1,2,4,9900),ev(2,100)); a=calibrate(prefix)
        self.assertEqual(a,calibrate(prefix)); self.assertEqual(a[(None,Side.BUY,0)].opportunities,1)
        with self.assertRaises(TypeError): a[(None,Side.BUY,0)]=Score(1,1,1)
