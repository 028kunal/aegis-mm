import sys
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from datetime import timedelta
sys.path.insert(0,str(Path(__file__).resolve().parents[2]/'benchmarks'))
from l2_checkpoint_probe import candidates,key_for,cache_size,acquire

class CheckpointProbeTests(unittest.TestCase):
    def test_frozen_calibration_hours(self):
        dates=candidates()
        self.assertEqual([d.hour for d in dates],[20,21,22])
        self.assertTrue(all(str(d.date())=='2026-11-01' for d in dates))
        self.assertEqual(key_for(dates[0],'orderbook'),'binance_spot/2026-11-01/20/BTCUSDT_orderbook.parquet')
        with self.assertRaises(ValueError): key_for(dates[0]+timedelta(days=5),'trades')
        with self.assertRaises(ValueError): key_for(dates[0],'invalid')
    def test_cap_counts_old_and_new_formats(self):
        with TemporaryDirectory() as d:
            root=Path(d); (root/'old.parquet.zst').write_bytes(b'123'); (root/'new.parquet').write_bytes(b'1234'); (root/'manifest.json').write_bytes(b'1')
            self.assertEqual(cache_size(root),7)
            with self.assertRaises(ValueError): acquire(root,'unknown.parquet',{},6)
    def test_cached_missing_manifest_rejected(self):
        with TemporaryDirectory() as d:
            root=Path(d); key=key_for(candidates()[0],'orderbook'); p=root/key; p.parent.mkdir(parents=True); p.write_bytes(b'PAR1')
            with self.assertRaisesRegex(ValueError,'integrity mismatch'): acquire(root,key,{},100)
