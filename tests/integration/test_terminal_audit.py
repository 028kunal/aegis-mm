import unittest
from aegis_mm.domain import MarketSnapshot, Side
from aegis_mm.edge_replay import audit_terminal, replay_timed
from aegis_mm.historical import ReplayConfig
from aegis_mm.ledger import Account, Lot, FeeSchedule, MONEY_SCALE
from integration.test_historical import events, Quotes

S=MONEY_SCALE

class TerminalAuditTests(unittest.TestCase):
    def test_long_marked_vs_flat(self):
        a=Account(1000*S,800*S-200,2,(Lot(2,100),),0,200,2)
        t=audit_terminal(a,MarketSnapshot(0,101,103,10,10),204,True,1)
        self.assertEqual(t.open_gross_units,4*S)
        self.assertEqual(t.flat_pnl_estimate_units,2*S-200-202)
        self.assertEqual((t.bought,t.sold,t.closed_pairs),(2,0,0))
    def test_short(self):
        a=Account(1000*S,1200*S-200,-2,(Lot(-2,100),),0,200,2)
        t=audit_terminal(a,MarketSnapshot(0,97,99,10,10),196,True,1)
        self.assertEqual(t.flat_pnl_estimate_units,2*S-200-198)
        self.assertEqual((t.bought,t.sold),(0,2))
    def test_flat(self):
        a=Account(1000*S,1004*S-100,0,(),4*S,100,4)
        t=audit_terminal(a,MarketSnapshot(0,None,None,0,0),2,False,1)
        self.assertEqual(t.flat_pnl_estimate_units,4*S-100)
        self.assertEqual(t.closed_pairs,2)
    def test_missing_or_thin_depth(self):
        a=Account(1000*S,800*S,2,(Lot(2,100),),0,0,2)
        m=MarketSnapshot(0,99,101,1,10)
        self.assertIsNone(audit_terminal(a,m,200,True,1).flat_pnl_estimate_units)
        self.assertEqual(audit_terminal(a,m,200,False,1).flat_estimate_status,'halt_or_missing_book')
    def test_real_replay(self):
        es=events(['34200.000,1,1,10,9800,1','34200.002,4,2,3,9800,1','34200.003,4,3,2,10200,-1'])
        r=replay_timed(es,Quotes(),ReplayConfig(fees=FeeSchedule(0,0)))
        t=r.terminal; f=r.financial
        self.assertEqual((t.bought,t.sold,t.closed_pairs),(3,2,2))
        self.assertEqual(t.realized_gross_units+t.open_gross_units-t.fees_units,f.pnl_units)
