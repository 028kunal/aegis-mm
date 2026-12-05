import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from aegis_mm.domain import MarketSnapshot
from aegis_mm.simulator import Observation
from aegis_mm.historical import ReplayConfig
from aegis_mm.matched import NAMES, matched_factory, matched_config, normalized
from aegis_mm.dashboard import run_session, read_evidence
from aegis_mm.market_tape import Regime

class MatchedTests(unittest.TestCase):
    def test_caps(self):
        c = matched_config(ReplayConfig())
        self.assertEqual((c.position_limit,c.max_order_size),(10,2))
        for n in NAMES:
            for pos in (-10,-9,0,9,10):
                obs=Observation(0,MarketSnapshot(0,98,102,10,10),100,pos,0,0,0,0)
                for q in matched_factory(n,1).quote(obs):
                    self.assertLessEqual(q.quantity,2)
                    self.assertLessEqual(abs(pos+q.side.sign*q.quantity),10)
    def test_normalization(self):
        self.assertIsNone(normalized(0,0))
        self.assertEqual(normalized(-2,4),-.5)
    def test_dashboard_selective(self):
        session=run_session(Regime.MIXED,'selective_edge',100)
        self.assertLessEqual(session['summary']['max_position'],10)
        self.assertEqual(session['summary']['soft_limit'],10)
    def test_evidence(self):
        with TemporaryDirectory() as tmp:
            root=Path(tmp); (root/'results').mkdir()
            for n in ('historical_edge_diagnostic','historical_matched'):
                (root/'results'/f'{n}.json').write_text(json.dumps({'classification':'diagnostic','runs':[{'financial':{'volume':2}}]}))
                self.assertEqual(read_evidence(root)[n]['runs'][0]['financial']['volume'],2)
    def test_unknown(self):
        with self.assertRaises(ValueError): matched_factory('not_a_strategy',1)
