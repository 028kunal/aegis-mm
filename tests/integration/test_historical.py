import io
import unittest
from dataclasses import replace
from aegis_mm.domain import OrderIntent, Side
from aegis_mm.historical import read_events, replay, ReplayConfig
from aegis_mm.ledger import FeeSchedule, MONEY_SCALE
from aegis_mm.risk import RiskPolicy


def events(rows, books=None):
    if books is None: books=['10200,10,9800,10']*len(rows)
    return tuple(read_events(io.StringIO('\n'.join(rows)),io.StringIO('\n'.join(books))))

class Quotes:
    def __init__(self): self.seen=[]
    def quote(self,o):
        self.seen.append(o)
        return (OrderIntent(Side.BUY,99,5),OrderIntent(Side.SELL,101,5))

class HistoricalTests(unittest.TestCase):
    def setUp(self):
        self.first='34200.000000000,1,1,10,9800,1'
        self.c=ReplayConfig(fees=FeeSchedule(0,0))

    def test_strict_through_and_causal(self):
        q=Quotes(); es=events([self.first,'34200.002,4,2,3,9800,1'],['10200,10,9800,10','10400,10,10000,10'])
        r=replay(es,q,self.c)
        self.assertEqual((r.fills,r.volume,r.final_position),(1,3,3))
        self.assertEqual(r.pnl_units,9*MONEY_SCALE)
        self.assertEqual(q.seen[0].reference_ticks,100)
        self.assertEqual(q.seen[0].previous_total_volume,0)
        self.assertEqual(q.seen[1].previous_signed_volume,-3)
        self.assertEqual(q.seen[1].reference_ticks,102)

    def test_equal_price_not_filled(self):
        r=replay(events([self.first,'34200.002,4,2,3,9900,1']),Quotes(),self.c)
        self.assertEqual(r.fills,0)

    def test_latency_and_equal_timestamp(self):
        for ts in ('34200.000','34200.000999999'):
            r=replay(events([self.first,f'{ts},4,2,3,9800,1']),Quotes(),self.c)
            self.assertEqual(r.fills,0)

    def test_hidden_and_cancel_not_filled(self):
        for kind in (2,3,5,6):
            r=replay(events([self.first,f'34200.002,{kind},2,3,9800,1']),Quotes(),self.c)
            self.assertEqual(r.fills,0)

    def test_sell_direction_and_volume(self):
        r=replay(events([self.first,'34200.002,4,2,100,10200,-1']),Quotes(),self.c)
        self.assertEqual((r.volume,r.final_position),(5,-5))

    def test_halt_and_resume(self):
        q=Quotes(); r=replay(events([self.first,'34200.002,7,0,0,-1,-1','34200.004,4,2,3,9800,1','34200.006,7,0,0,0,-1','34200.008,7,0,0,1,-1','34200.010,4,3,3,9800,1']),q,self.c)
        self.assertEqual(r.volume,3)
        self.assertEqual([o.step for o in q.seen],[0,4,5])

    def test_missing_depth_and_cross(self):
        es=events([self.first,'34200.002,4,2,3,9800,1','34200.004,1,3,1,9800,1'],['9999999999,0,9800,10','9800,10,9800,10','10200,10,9800,10'])
        q=Quotes(); r=replay(es,q,self.c)
        self.assertEqual(r.fills,0); self.assertEqual([o.step for o in q.seen],[2])

    def test_alignment_and_chronology(self):
        for rows,books in [([self.first,self.first],['10200,10,9800,10']),([self.first,'34199,1,2,1,9800,1'],None),([self.first,'NaN,1,2,1,9800,1'],None)]:
            with self.assertRaises(ValueError): events(rows,books)

    def test_risk_no_overfill_and_replay_determinism(self):
        es=events([self.first]+[f'{34200+i/1000:.3f},4,2,100,9800,1' for i in range(1,11)])
        c=replace(self.c,position_limit=5)
        a=replay(es,Quotes(),c); b=replay(es,Quotes(),c)
        self.assertEqual(a,b); self.assertEqual(a.final_position,5); self.assertGreater(a.rejected,0)

    def test_fee_exact(self):
        r=replay(events([self.first,'34200.002,4,2,3,9800,1']),Quotes(),replace(self.c,fees=FeeSchedule(1,1)))
        self.assertEqual(r.fees_units,297)

    def test_duplicate_timestamp_preserved(self):
        es=events([self.first,self.first]); self.assertEqual(es[1].market.sequence,1)
        self.assertEqual(es[0].timestamp_ns,es[1].timestamp_ns)

    def test_price_scaling_outward(self):
        es=events([self.first],['10201,10,9899,10'])
        self.assertEqual((es[0].market.best_bid,es[0].market.best_ask),(98,103))
