import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from aegis_mm.dashboard import run_session, read_evidence, build_payload
from aegis_mm.online import OnlineAdaptive
from aegis_mm.cost_aware import CostPolicy
from aegis_mm.market_tape import Regime, TapeConfig
from aegis_mm.simulator import Simulator, SimulationConfig
from aegis_mm.ledger import FeeSchedule, MONEY_SCALE

class FinalDashboardTests(unittest.TestCase):
    def test_online_replay_matches_engine(self):
        expected=Simulator(SimulationConfig(TapeConfig(30,42,Regime.MIXED),fees=FeeSchedule(1,1))).run(OnlineAdaptive(CostPolicy(maker_bps=1)))
        observed=run_session(Regime.MIXED,'online_adaptive',30)
        self.assertEqual(observed['summary']['pnl'],expected.final_pnl_units/MONEY_SCALE)
        self.assertEqual(observed['summary']['volume'],expected.total_agent_volume)
    def test_five_strategies(self):
        with TemporaryDirectory() as tmp:
            result=build_payload(Path(tmp),steps=5)
        self.assertEqual(sum(len(g) for g in result['sessions'].values()),40)
        for group in result['sessions'].values():
            self.assertIn('online_adaptive',group)
            self.assertEqual(len({tuple(r['price'] for r in v['records']) for v in group.values()}),1)
    def test_online_evidence_and_smoke_rejection(self):
        with TemporaryDirectory() as tmp:
            root=Path(tmp); (root/'results').mkdir(); path=root/'results'/'online_evaluation.json'
            data={'smoke':False,'summary':{'1':{'aegis_cost':{'mean_pnl':-1}}},'paired':{},'historical':[]}
            path.write_text(json.dumps(data))
            self.assertEqual(read_evidence(root)['online_evaluation']['summary'],data['summary'])
            data['smoke']=True; path.write_text(json.dumps(data))
            with self.assertRaises(ValueError): read_evidence(root)
