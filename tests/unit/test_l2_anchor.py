import sys
from pathlib import Path
import unittest

# Benchmarks are executable scripts, not installed packages.
sys.path.insert(0,str(Path(__file__).resolve().parents[2]/'benchmarks'))
from l2_anchor import checked_rows, new_stats, HOUR_NS, TARGET, book_path
from aegis_mm.l2_ingest import audit_book


def row(ts,kind='update',first=11,final=11,sid=None,side='bid',price='100',qty='1'):
    return dict(received_time=ts,event_time=ts,symbol='BTCUSDT',event_type=kind,
                first_update_id=first,final_update_id=final,last_update_id=sid,
                side=side,price=price,quantity=qty)


def snapshot(ts):
    return [row(ts,'snapshot',None,None,10),row(ts,'snapshot',None,None,10,'ask','101')]


class AnchorTests(unittest.TestCase):
    def test_continuous_cross_hour(self):
        a,b=new_stats(),new_stats()
        earlier=[row(1),*snapshot(2),row(3)]
        later=[row(HOUR_NS+1,first=12,final=12)]
        out=audit_book((*checked_rows(earlier,0,4,a,trim_prefix=True),
                        *checked_rows(later,HOUR_NS,1,b)),0,2*HOUR_NS)
        self.assertTrue(out['strict_probe_pass'])
        self.assertEqual(a['warmup_prefix_rows'],1)
        self.assertEqual(b['warmup_prefix_rows'],0)
    def test_cross_hour_gap(self):
        out=audit_book(snapshot(2)+[row(3),row(HOUR_NS+1,first=13,final=13)],0,2*HOUR_NS)
        self.assertFalse(out['strict_probe_pass'])
        self.assertEqual(out['sequence_gaps'],1)
    def test_missing_snapshot_and_empty_hour(self):
        for rows,n in (([row(1)],1),([],0)):
            with self.assertRaises(ValueError):
                list(checked_rows(rows,0,n,new_stats(),trim_prefix=True))
    def test_wrong_hour_and_truncated_rows(self):
        for rows,n in (([row(HOUR_NS)],1),([row(1)],2)):
            with self.assertRaises(ValueError):
                list(checked_rows(rows,0,n,new_stats()))
    def test_path(self):
        self.assertEqual(book_path(TARGET),'binance_spot/2025-08-01/20/BTCUSDT_orderbook.parquet.zst')
