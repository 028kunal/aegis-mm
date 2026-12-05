import unittest
from dataclasses import replace
from aegis_mm.domain import Side,OrderIntent
from aegis_mm.l2 import Depth
from aegis_mm.ledger import Account,Lot,MONEY_SCALE
from aegis_mm.queue_replay import QueueVenue,TapeTrade
from aegis_mm.quote_ev import NS
from aegis_mm.l2_portfolio import SpotAdmission,replay,USD_UNITS
from aegis_mm.l2_cycle import CyclePolicy,config,assess,NAMES,POLICIES

P=100_000_000;Q=100_000

def depth(ts=0,seq=1):
    return Depth(ts,seq,((P-1000,Q),(P-10000,Q),(P-30000,Q)),((P+1000,Q),(P+20000,Q),(P+40000,Q)))

def fixture_sessions():
    out=[]
    for d in range(1,4):
        for h in (4,12,20):
            rows=[]
            for n in NAMES:
                positive=n=='cycle_discount_2bps'
                rows.append({'strategy':n,'liquidated_units':USD_UNITS if positive else 0,'paired_atoms':200000 if positive else 0,'maker_fee_units':100 if positive else 0,'realized_gross_units':USD_UNITS if positive else 0,'halt':None,'counts':{'fills':20 if positive else 0}})
            out.append({'hour':f'2026-11-{d:02d}T{h:02d}:00:00+00:00','results':rows})
    return out

class CycleTests(unittest.TestCase):
    def test_visible_discount(self):
        c=config();d=depth();a=Account(c.cash_units,c.cash_units)
        self.assertEqual(CyclePolicy(1)(d,None,a,c,0)[0].price_ticks,P-10000)
        self.assertEqual(CyclePolicy(2)(d,None,a,c,0)[0].price_ticks,P-30000)
        self.assertEqual(CyclePolicy(3)(d,None,a,c,0)[0].price_ticks,P-30000)
    def test_no_fabricated_depth(self):
        c=config();d=Depth(0,1,((P-1,Q),),((P+1,Q),));a=Account(c.cash_units,c.cash_units)
        self.assertEqual(CyclePolicy(1)(d,None,a,c,0),())
    def test_fee_aware_fifo_exit(self):
        c=config();a=Account(c.cash_units,c.cash_units,Q,(Lot(Q,P),))
        i=CyclePolicy(1)(depth(),None,a,c,0)[0];self.assertEqual(i.price_ticks,P+40000)
        self.assertGreaterEqual(i.price_ticks*i.quantity*(10000-c.trial.maker_bps),P*Q*(10000+c.trial.maker_bps+1))
    def test_timeout_is_passive(self):
        c=config();a=Account(c.cash_units,c.cash_units,Q,(Lot(Q,P+100000),))
        self.assertEqual(CyclePolicy(1)(depth(),None,a,c,0),())
        i=CyclePolicy(1)(depth(),None,a,c,c.exit_after_ns)[0]
        self.assertEqual(i.side,Side.SELL);self.assertEqual(i.price_ticks,P+1000)
    def test_actual_roundtrip_with_fee(self):
        c=config();policy=CyclePolicy(1)
        def d(ts,seq):return Depth(ts,seq,((P-30000,Q),(P-40000,Q)),((P+30000,Q),(P+40000,Q)))
        def stream():
            for i in range(1,6):yield d(i*NS,i)
            yield d(5*NS+10_000_000,6);yield TapeTrade(5*NS+20_000_000,1,Side.SELL,P-30000,2*Q)
            yield d(6*NS+10_000_000,7);yield d(6*NS+20_000_000,8);yield TapeTrade(6*NS+30_000_000,2,Side.BUY,P+30000,2*Q)
            for i in range(7,19):yield d(i*NS,i+2)
        # End at 19 means decisions stop at 9; no further fills after first roundtrip.
        _,rs=replay(stream(),0,19*NS,None,c,('cycle',),{'cycle':policy})
        r=rs[0];self.assertEqual(r['paired_atoms'],Q);self.assertEqual(r['terminal_position_atoms'],0)
        self.assertEqual(r['liquidated_units'],60000*Q*MONEY_SCALE-r['maker_fee_units']);self.assertGreater(r['liquidated_units'],0)
    def test_pending_self_cross(self):
        c=config();v=QueueVenue(c.position_limit,Q,0,100);v.observe(depth())
        v.position=Q;v.submit(OrderIntent(Side.SELL,P+1000,Q));v.cancel(Side.SELL)
        a=Account(c.cash_units,c.cash_units,Q,(Lot(Q,P),))
        self.assertEqual(SpotAdmission(c).reason(a,v,OrderIntent(Side.BUY,P+1000,Q)),'self_cross')
    def test_nominate_only_eligible(self):
        checks,n=assess(fixture_sessions());self.assertEqual(n,'cycle_discount_2bps');self.assertTrue(checks[n]['eligible']);self.assertFalse(checks['cycle_discount_1bps']['eligible'])
    def test_no_trade_is_not_success(self):
        s=fixture_sessions()
        for x in s:
            for r in x['results']:
                r.update(liquidated_units=0,paired_atoms=0,maker_fee_units=0,realized_gross_units=0,counts={})
        self.assertIsNone(assess(s)[1])
    def test_open_inventory_profit_cannot_pass(self):
        s=fixture_sessions()
        for x in s:
            for r in x['results']:
                if r['strategy']=='cycle_discount_2bps': r['realized_gross_units']=0
        self.assertIsNone(assess(s)[1])
    def test_incomplete_liquidation_fails(self):
        s=fixture_sessions();next(r for r in s[0]['results'] if r['strategy']=='cycle_discount_2bps')['liquidated_units']=None
        self.assertIsNone(assess(s)[1])
    def test_holdout_or_missing_rejected(self):
        s=fixture_sessions();s[0]['hour']='2026-11-06T04:00:00+00:00'
        with self.assertRaises(ValueError):assess(s)
        with self.assertRaises(ValueError):assess(fixture_sessions()[:-1])

if __name__=='__main__':unittest.main()
