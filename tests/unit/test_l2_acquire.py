import importlib.util
from pathlib import Path
from tempfile import TemporaryDirectory
from io import BytesIO
import unittest

spec=importlib.util.spec_from_file_location('l2_acquire',Path(__file__).resolve().parents[2]/'benchmarks'/'l2_acquire.py')
m=importlib.util.module_from_spec(spec); spec.loader.exec_module(m)

class Response(BytesIO):
    def __init__(self, body, length=None):
        super().__init__(body); self.headers={} if length is None else {'Content-Length':str(length)}

class AcquisitionTests(unittest.TestCase):
    def test_split_disjoint(self):
        sets=[set(m.plan(s)) for s in ('calibration','development','holdout')]
        self.assertEqual([len(x) for x in sets],[144,96,240])
        self.assertEqual(len(set.union(*sets)),480); self.assertTrue(set(m.plan('probe'))<=sets[0])
    def test_success(self):
        with TemporaryDirectory() as td:
            p=Path(td)/'test'; payload=b'PAR1abc'
            self.assertEqual(m.fetch('https://example.com',p,7,lambda *a,**k:Response(payload,7)),7)
            self.assertEqual(p.read_bytes(),payload); self.assertTrue(m.valid_header(p))
    def test_bounded_and_invalid(self):
        for body,cap,length in [(b'PAR1abc',6,None),(b'PAR1abc',6,7),(b'html',10,None),(b'PAR1',10,9)]:
            with TemporaryDirectory() as td:
                p=Path(td)/'test'
                with self.assertRaises(ValueError): m.fetch('https://example.com',p,cap,lambda *a,**k:Response(body,length))
                self.assertFalse(p.exists()); self.assertFalse(p.with_name('test.part').exists())
