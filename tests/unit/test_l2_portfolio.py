import unittest
from dataclasses import replace
from aegis_mm.domain import Side, OrderIntent
from aegis_mm.l2 import Depth
from aegis_mm.queue_replay import TapeTrade, QueueVenue
from aegis_mm.ledger import Account, Lot, MONEY_SCALE
from aegis_mm.quote_ev import NS, Config
from aegis_mm.l2_features import MicroFeatures
from aegis_mm.l2_portfolio import Portfolio, PortfolioConfig, SpotAdmission, proposals, replay, USD_UNITS

P=100_000_000
Q=100_000

def depth(ts,seq,b=P,a=P+10000,bq=Q,aq=Q):
    return Depth(ts,seq,((b,bq),(b-10000,bq)),((a,aq),(a+10000,aq)))

def tape():
    # Quote at t=5, activation next update, fill only after queue ahead depleted.
    for i in range(1,6): yield depth(i*NS,i)
    yield depth(5*NS+10_000_000,6)
    yield TapeTrade(5*NS+20_000_000,1,Side.SELL,P,2*Q)
    # After buy, next decision posts sell, then a trade consumes queue.
    yield depth(6*NS+10_000_000,7)
    yield depth(6*NS+20_000_000,8)
    yield TapeTrade(6*NS+30_000_000,2,Side.BUY,P+10000,2*Q)
    for i in range(7,14): yield depth(i*NS,i+2)

class PortfolioTests(unittest.TestCase):
    def test_no_trade(self):
        _,rows=replay(tape(),0,14*NS,None,names=('no_trade',))
        r=rows[0]; self.assertEqual(r['liquidated_units'],0); self.assertEqual(r['maker_fee_units'],0); self.assertEqual(r['paired_atoms'],0)
    def test_fixed_roundtrip(self):
        _,rows=replay(tape(),0,14*NS,None,names=('fixed_bbo',))
        r=rows[0]; self.assertEqual(r['buy_atoms'],Q); self.assertEqual(r['sell_atoms'],Q)
        self.assertEqual(r['realized_gross_units'],10000*Q*MONEY_SCALE)
        self.assertEqual(r['liquidated_units'],r['realized_gross_units']-r['maker_fee_units'])
        self.assertEqual(r['terminal_position_atoms'],0)
    def test_no_short(self):
        v=QueueVenue(5*Q,Q,0,0); v.observe(depth(0,1))
        self.assertEqual(SpotAdmission(PortfolioConfig()).reason(Account(100,100),v,OrderIntent(Side.SELL,P+10000,Q)),'base')
    def test_no_borrow(self):
        v=QueueVenue(5*Q,Q,0,0); v.observe(depth(0,1))
        self.assertEqual(SpotAdmission(PortfolioConfig()).reason(Account(100,100),v,OrderIntent(Side.BUY,P,Q)),'cash')
    def test_pending_reserved(self):
        c=PortfolioConfig(); v=QueueVenue(5*Q,Q,0,1000); v.observe(depth(0,1)); v.submit(OrderIntent(Side.BUY,P,Q)); v.cancel(Side.BUY)
        self.assertEqual(SpotAdmission(c).reserved(v),(P*Q*10001,0,Q)); v.advance_time(1001); self.assertEqual(SpotAdmission(c).reserved(v),(0,0,0))
    def test_cycle_fee_floor(self):
        c=PortfolioConfig(); d=depth(0,1); f=MicroFeatures().depth(d); a=Account(100,100)
        self.assertEqual(proposals('passive_cycle',d,f,a,None,c,0),())
        wide=Depth(0,1,((P-100000,Q),(P-110000,Q)),((P+100000,Q),(P+110000,Q)))
        self.assertEqual(proposals('passive_cycle',wide,MicroFeatures().depth(wide),a,None,c,0)[0].side,Side.BUY)
    def test_cycle_timeout_exit(self):
        c=PortfolioConfig(); d=depth(0,1); f=MicroFeatures().depth(d); a=Account(100,100,Q,(Lot(Q,P+50000),))
        self.assertEqual(proposals('passive_cycle',d,f,a,None,c,0),())
        self.assertEqual(proposals('passive_cycle',d,f,a,None,c,c.exit_after_ns)[0].side,Side.SELL)
    def test_stale_halt(self):
        p=Portfolio('fixed_bbo',0,20*NS)
        p.event(depth(NS,1),None); p.event(depth(5*NS,2),None)
        self.assertEqual(p.halt,'stale_depth'); self.assertEqual(p.counts['submitted'],0)
    def test_no_model_no_quote(self):
        _,rows=replay(tape(),0,14*NS,None,names=('queue_ev',))
        self.assertEqual(rows[0]['counts'].get('submitted',0),0)
    def test_incomplete_terminal_liquidation(self):
        # Simulate legitimate buy before stop; terminal top-level depth insufficient.
        p=Portfolio('fixed_bbo',0,14*NS)
        for i in range(1,6): p.event(depth(i*NS,i),None)
        p.event(depth(5*NS+10_000_000,6),None); p.event(TapeTrade(5*NS+20_000_000,1,Side.SELL,P,2*Q))
        for i in range(6,14): p.event(depth(i*NS,i+1,bq=1),None)
        r=p.finish(); self.assertIsNone(r['liquidated_units']); self.assertGreater(r['remaining_liquidation_atoms'],0)

if __name__=='__main__': unittest.main()
