import unittest
from dataclasses import replace
from aegis_mm.domain import Side
from aegis_mm.l2 import Depth
from aegis_mm.queue_replay import TapeTrade
from aegis_mm.quote_ev import NS
from aegis_mm.research.cycles import (BLOCK,ACTIONS,DAYS,config,labels,validate,target,fit,choose,metrics,assess,CycleModel,candidates)
from aegis_mm.research.signals import Signals,FEATURE_NAMES

P=100_000_000;Q=100_000;N=len(FEATURE_NAMES)

def book(ts,seq):return Depth(ts,seq,((P,Q),(P-100,Q),(P-20000,Q)),((P+40000,Q),(P+50000,Q)))

def tape(fill=True,exit=True):
    seq=0;trade=0
    for i in range(120):
        yield book(i*NS,seq);seq+=1
        if i==5 and fill or i==12 and exit and fill:
            yield book(i*NS+2_000_000,seq);seq+=1;trade+=1
            yield TapeTrade(i*NS+3_000_000,trade,Side.SELL if i==5 else Side.BUY,P if i==5 else P+40000,2*Q)

class CycleTests(unittest.TestCase):
    def test_profitable_cycle(self):
        rows=labels(tape(),0,BLOCK)[0]['rows'];r=rows[0]
        self.assertEqual(r['result']['buy_atoms'],Q);self.assertEqual(r['result']['paired_atoms'],Q)
        self.assertGreater(target(r),0);self.assertEqual(r['result']['terminal_position_atoms'],0)
        self.assertGreater(r['result']['maker_fee_units'],0)
    def test_liquidation_counted(self):
        r=labels(tape(exit=False),0,BLOCK)[0]['rows'][0]
        self.assertEqual(r['result']['terminal_position_atoms'],Q)
        self.assertLess(target(r),0);self.assertGreater(r['result']['liquidation_fee_units'],0)
    def test_no_fill_is_zero(self):
        rows=labels(tape(fill=False),0,BLOCK)[0]['rows'];self.assertTrue(rows)
        self.assertTrue(all(target(r)==0 for r in rows))
    def test_missing_blocks_explicit(self):
        self.assertEqual(labels([],0,BLOCK*2),[{'start':0,'rows':[]},{'start':BLOCK,'rows':[]}])
    def test_no_fake_label(self):
        r=labels(tape(),0,BLOCK)[0]['rows'][0];r['result']['halt']='stale_depth';self.assertIsNone(target(r))
    def test_no_reentry(self):
        r=labels(tape(),0,BLOCK)[0]['rows'][0];self.assertEqual(r['result']['buy_atoms'],Q)
    def test_invalid_timing(self):
        b=labels(tape(),0,BLOCK);b[0]['rows'][0]['ts']=BLOCK
        with self.assertRaises(ValueError):validate(b,0,BLOCK)
    def test_accounting_tamper(self):
        b=labels(tape(),0,BLOCK);b[0]['rows'][0]['result']['marked_units']+=1
        with self.assertRaises(ValueError):validate(b,0,BLOCK)
    def test_unsupported_fit(self):self.assertIsNone(fit(labels(tape(),0,BLOCK),tuple(range(N))))
    def test_choose_features_not_future(self):
        b=labels(tape(),0,BLOCK)[0];m=CycleModel((),(),(),(1.,),100,30)
        self.assertEqual(choose(b['rows'],m),'touch')
        for r in b['rows']:r['result']['liquidated_units']=-999
        self.assertEqual(choose(b['rows'],m),'touch')
    def test_negative_ev_abstains(self):
        b=labels(tape(),0,BLOCK)[0];m=CycleModel((),(),(),(-1.,),100,30)
        self.assertIsNone(choose(b['rows'],m))
    def test_only_one_action(self):
        b=labels(tape(),0,BLOCK)[0];m=metrics([b],lambda rows:'touch')
        self.assertEqual(m['selected'],1);self.assertEqual(m['paired'],Q)
    def test_incomplete_selected_invalidates(self):
        b=labels(tape(),0,BLOCK)[0];b['rows'][0]['result']['liquidated_units']=None
        m=metrics([b],lambda rows:'touch');self.assertIsNone(m['total']);self.assertFalse(m['safe'])
    def test_gate_rejects_insufficient(self):
        days={d:labels(tape(fill=False),0,BLOCK) for d in DAYS}
        _,_,_,g,ok=assess(days);self.assertFalse(ok);self.assertFalse(g['model_support']);self.assertFalse(g['positive_both_days'])
    def test_ridge_fit(self):
        positive=labels(tape(),0,BLOCK);zero=labels(tape(fill=False),0,BLOCK)
        m=fit(positive*30+zero*30,(2,4))
        self.assertIsNotNone(m);self.assertGreater(m.fills,29)
        self.assertTrue(all(isinstance(x,float) for x in m.coefficients))
