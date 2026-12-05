import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from aegis_mm.dashboard import build_payload, read_evidence, render_html, run_session
from aegis_mm.evaluation import factory
from aegis_mm.ledger import FeeSchedule, MONEY_SCALE
from aegis_mm.market_tape import Regime, TapeConfig
from aegis_mm.simulator import SimulationConfig, Simulator


class DashboardTests(unittest.TestCase):
    def test_instrumentation_matches_engine(self):
        result = Simulator(SimulationConfig(TapeConfig(30, 42, Regime.TOXIC), fees=FeeSchedule(1, 1))).run(factory('aegis_cost', 1))
        trace = run_session(Regime.TOXIC, 'aegis_cost', 30)
        self.assertEqual(trace['summary']['pnl'], result.final_pnl_units / MONEY_SCALE)
        self.assertEqual([x['position'] for x in trace['records']], [r.position for r in result.records])
        self.assertEqual(trace['summary']['volume'], result.total_agent_volume)

    def test_same_reference_path(self):
        with TemporaryDirectory() as tmp:
            payload = build_payload(Path(tmp), steps=5)
        self.assertEqual(len(payload['sessions']), 8)
        for group in payload['sessions'].values():
            paths = [tuple(r['price'] for r in v['records']) for v in group.values()]
            self.assertEqual(len(set(paths)), 1)
        self.assertEqual(payload['evidence'], {})

    def test_escape_script(self):
        result = render_html('<script>__AEGIS_PAYLOAD__</script>', {'x': '</script><script>alert(1)</script>'})
        self.assertEqual(result.count('<script>'), 1)
        self.assertEqual(json.loads(result[8:-9])['x'], '</script><script>alert(1)</script>')

    def test_evidence_hash(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp); (root/'results').mkdir()
            (root/'results'/'holdout.json').write_text('{"classification":"frozen","summary":{}}')
            self.assertEqual(len(read_evidence(root)['holdout']['sha256']), 64)

    def test_reject_smoke(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp); (root/'results').mkdir()
            (root/'results'/'holdout.json').write_text('{"classification":"smoke only"}')
            with self.assertRaises(ValueError): read_evidence(root)

    def test_bounds(self):
        for steps, fee in ((0,1),(1001,1),(10,4)):
            with self.assertRaises(ValueError): build_payload(Path('.'), steps=steps, fee=fee)
