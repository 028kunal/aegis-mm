import unittest
from dataclasses import asdict,replace
from aegis_mm.domain import Side
from aegis_mm.l2 import Depth
from aegis_mm.queue_replay import TapeTrade
from aegis_mm.ledger import Account,Lot
from aegis_mm.quote_ev import NS
from aegis_mm.research.signals import Signals
from aegis_mm.research.learning import Model,N
from aegis_mm.research.policy import LearnedCycle,load_model,missing_audit,replay,assess,config,NAMES,INDICES

P=100_000_000;Q=100_000

def book(ts,seq):return Depth(ts,seq,((P,Q),(P-10000,Q)),((P+30000,Q),(P+40000,Q)))
def model(edge=10,indices=()):
    k=len(indices);return Model(indices,(0.,)*k,(1.,)*k,(5.,)+(0.,)*k,(5.,)+(0.,)*k,(edge,)+(0.,)*k,(edge,)+(0.,)*k,100,40)
def frame():
    s=Signals()
    for i in range(6):f=s.push(book(i*NS,i))
    return f

def label(missing=False,target=True):return dict(ts=0,x=[0.]*N,quantity=100,filled=100,ambiguous=False,activated=True,missing=missing,net=1. if target else None,markout=1. if target else None)

class PolicyTests(unittest.TestCase):
    def test_model_roundtrip(self):self.assertEqual(load_model(asdict(model()),()),model())
    def test_invalid_model_dimensions(self):
        with self.assertRaises(ValueError):load_model(asdict(replace(model(),net=(0.,1.))),())
    def test_nonfinite_model(self):
        with self.assertRaises(ValueError):load_model(asdict(replace(model(),markout=(float('nan'),))),())
    def test_missing_target_vs_any_horizon(self):
        a=missing_audit([label(True),label(True,False),label()]);self.assertEqual(a['flagged_atoms'],200);self.assertEqual(a['target_absent_atoms'],100);self.assertFalse(a['acceptable'])
    def test_quality_gate_exact(self):
        self.assertTrue(missing_audit([label(True)]+[label()]*99)['acceptable'])
        self.assertFalse(missing_audit([label(True)]+[label()]*98)['acceptable'])
    def test_no_entry_when_negative(self):self.assertEqual(LearnedCycle(model(-1))(book(5*NS,5),frame(),Account(0,0),config(),0),())
    def test_fee_floor(self):self.assertEqual(LearnedCycle(model(2))(book(5*NS,5),frame(),Account(0,0),config(),0),())
    def test_positive_entry(self):self.assertEqual(LearnedCycle(model())(book(5*NS,5),frame(),Account(0,0),config(),0)[0].side,Side.BUY)
    def test_no_extrapolation(self):
        m=replace(model(indices=(0,)),means=(100.,));p=LearnedCycle(m)
        self.assertEqual(p(book(5*NS,5),frame(),Account(0,0),config(),0),());self.assertEqual(p.counts['out_of_support'],2)
    def test_inventory_exit_even_negative_model(self):
        a=Account(0,0,Q,(Lot(Q,P),));o=LearnedCycle(model(-1))(book(5*NS,5),None,a,config(),0)[0];self.assertEqual(o.side,Side.SELL);self.assertEqual(o.price_ticks,P+30000)
    def test_timeout_exit(self):
        a=Account(0,0,Q,(Lot(Q,P+100000),));p=LearnedCycle(model(-1));self.assertEqual(p(book(5*NS,5),None,a,config(),config().exit_after_ns)[0].side,Side.SELL)
    def test_replay_roundtrip(self):
        seq=0;events=[]
        for i in range(26):
            events.append(book(i*NS,seq));seq+=1
            if i in (5,15):
                events.append(book(i*NS+2_000_000,seq));seq+=1
                events.append(TapeTrade(i*NS+3_000_000,1 if i==5 else 2,Side.SELL if i==5 else Side.BUY,P if i==5 else P+30000,2*Q))
        _,rs,_=replay(events,0,26*NS,{n:model(indices=idx) for n,idx in INDICES.items()})
        r=next(r for r in rs if r['strategy']=='ml_constant');self.assertEqual(r['paired_atoms'],Q);self.assertGreater(r['liquidated_units'],0);self.assertEqual(r['terminal_position_atoms'],0)
    def test_gates_reject_inactive(self):
        ss=[]
        for day in ('2026-11-02','2026-11-03'):
            for h in range(18):ss.append({'hour':f'{day}T{h:02}:00:00+00:00','results':[dict(strategy=n,liquidated_units=0,paired_atoms=0,counts={},realized_gross_units=0,maker_fee_units=0,halt=None) for n in NAMES]})
        _,g,ok=assess(ss,{d:{'acceptable':True} for d in ('2026-11-01','2026-11-02','2026-11-03')});self.assertFalse(ok);self.assertTrue(g['coverage']);self.assertFalse(g['positive_both_days']);self.assertFalse(g['paired_every_day'])
