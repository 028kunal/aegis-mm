import unittest
from aegis_mm.l2_ingest import atoms, audit_book, audit_trades


def book(ts, kind, first, final, sid, levels):
    return [dict(received_time=ts,event_time=ts,symbol='BTCUSDT',event_type=kind,
                 first_update_id=first,final_update_id=final,last_update_id=sid,
                 side=s,price=p,quantity=q) for s,p,q in levels]


def snap(ts=1,sid=10):
    return book(ts,'snapshot',None,None,sid,[('bid','100','1'),('ask','101','1')])


def update(ts=2,first=11,final=12):
    return book(ts,'update',first,final,None,[('bid','100','2')])


def trade(ts,tid,maker=False):
    return dict(received_time=ts,event_time=ts,trade_time=ts,symbol='BTCUSDT',trade_id=str(tid),
                price='100.01',quantity='0.00001',is_buyer_maker=maker)


class L2IngestTests(unittest.TestCase):
    def test_atoms(self):
        self.assertEqual(atoms('0.00000001'),1)
        self.assertEqual(atoms('100.01'),10001000000)
        for invalid in (1.1,'0.000000001','NaN','-1'):
            with self.assertRaises(ValueError): atoms(invalid)
    def test_snapshot_overlap_and_continuity(self):
        out=audit_book(snap()+update(first=9)+update(3,13,14),0,100)
        self.assertTrue(out['strict_probe_pass'])
        self.assertEqual(out['valid_book_messages'],3)
    def test_gap_invalidates_until_snapshot(self):
        out=audit_book(snap()+update(first=12)+update(3,13,14)+snap(4,14)+update(5,15,15),0,100)
        self.assertFalse(out['strict_probe_pass'])
        self.assertEqual(out['sequence_gaps'],1)
        self.assertEqual(out['unanchored_updates'],1)
        self.assertTrue(out['final_book_valid'])
    def test_no_snapshot(self):
        self.assertFalse(audit_book(update(),0,100)['strict_probe_pass'])
    def test_crossed(self):
        out=audit_book(snap()+book(2,'update',11,11,None,[('bid','102','1')]),0,100)
        self.assertEqual(out['invalid_bbo'],1)
        self.assertFalse(out['strict_probe_pass'])
    def test_duplicate_snapshot(self):
        out=audit_book(snap()+snap(2)+update(3),0,100)
        self.assertEqual(out['duplicate_snapshots'],1)
        self.assertTrue(out['strict_probe_pass'])
    def test_noop(self):
        out=audit_book(snap()+book(2,'update',11,11,None,[('noop','0','0')]),0,100)
        self.assertTrue(out['strict_probe_pass'])
    def test_trade_direction_and_gap(self):
        out=audit_trades([trade(1,10),trade(2,11,True)],0,100)
        self.assertTrue(out['strict_probe_pass'])
        self.assertEqual(out['sell_aggressor'],1)
        self.assertFalse(audit_trades([trade(1,10),trade(2,12)],0,100)['strict_probe_pass'])
    def test_timestamp_and_duplicate(self):
        out=audit_trades([trade(2,10),trade(1,10)],0,100)
        self.assertEqual(out['receive_time_reversals'],1)
        self.assertEqual(out['duplicate_or_reversed_ids'],1)
        self.assertFalse(out['strict_probe_pass'])
    def test_conflicting_snapshot(self):
        conflicting=book(2,'snapshot',None,None,10,[('bid','99','1'),('ask','101','1')])
        out=audit_book(snap()+conflicting+update(3),0,100)
        self.assertFalse(out['strict_probe_pass'])
        self.assertEqual(out['conflicting_snapshots'],1)
    def test_post_anchor_duplicate_update(self):
        out=audit_book(snap()+update()+update(3),0,100)
        self.assertFalse(out['strict_probe_pass'])
        self.assertEqual(out['post_anchor_stale_updates'],1)
