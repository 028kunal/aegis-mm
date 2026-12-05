import unittest
from aegis_mm.profiling import percentiles_ns, scale_case, fingerprint, CONFIRMATION_SEEDS
from aegis_mm.evaluation import HOLDOUT_SEEDS, STRESS_SEEDS, factory
from aegis_mm.simulator import Simulator, SimulationConfig
from aegis_mm.market_tape import TapeConfig

class ProfilingTests(unittest.TestCase):
    def test_nearest_rank(self):
        self.assertEqual(percentiles_ns(list(range(1000,101000,1000))),{'count':100,'p50_us':50,'p95_us':95,'p99_us':99,'p100_us':100})
    def test_invalid_timings(self):
        for x in ([],[-1],[True],[1.2]):
            with self.assertRaises(ValueError): percentiles_ns(x)
    def test_instrumentation_determinism(self):
        report=scale_case(12,2)
        self.assertEqual(len(report['elapsed_samples_s']),2)
        self.assertEqual(report['decision_latency']['count'],12)
        self.assertGreater(report['peak_traced_bytes'],0)
        self.assertLessEqual(report['max_abs_position'],50)
    def test_confirmation_seeds(self):
        self.assertFalse(set(CONFIRMATION_SEEDS)&(set(HOLDOUT_SEEDS)|set(STRESS_SEEDS)|{4,17,42}))
    def test_fingerprint(self):
        sim=Simulator(SimulationConfig(TapeConfig(10,13)))
        self.assertEqual(fingerprint(sim.run(factory('aegis_cost',0))),fingerprint(sim.run(factory('aegis_cost',0))))
