import unittest
from aegis_mm.evaluation import (HOLDOUT_SEEDS, STRESS_SEEDS, PRIMARY, ABLATIONS,
    factory, run_case, summarize, paired_cluster_interval)
from aegis_mm.market_tape import Regime

class EvaluationTests(unittest.TestCase):
    def test_seeds_disjoint(self):
        self.assertFalse(set(HOLDOUT_SEEDS)&set(STRESS_SEEDS))
        self.assertFalse((set(HOLDOUT_SEEDS)|set(STRESS_SEEDS))&{4,17})
    def test_all_variants(self):
        for name in PRIMARY+ABLATIONS:
            r=run_case(101,Regime.TOXIC,15,name,1)
            self.assertLessEqual(r['max_position'],50)
            self.assertLessEqual(r['quote_steps'],15)
            self.assertAlmostEqual(r['pnl']+r['fees'],r['gross_pnl'])
    def test_unknown_variant(self):
        with self.assertRaises(ValueError): factory('unknown',0)
    def test_reproducible_financial_result(self):
        a=run_case(137,Regime.MIXED,20,'aegis_cost'); b=run_case(137,Regime.MIXED,20,'aegis_cost')
        a.pop('elapsed_seconds'); b.pop('elapsed_seconds'); self.assertEqual(a,b)
    def test_summary(self):
        a=run_case(101,Regime.NORMAL,20,'fixed')
        s=summarize([a]); self.assertEqual(s['mean_pnl'],a['pnl']); self.assertEqual(s['runs'],1)
        with self.assertRaises(ValueError): summarize([])
    def test_paired_bootstrap(self):
        rows=[]
        for seed in (1,2,3):
            for name,pnl in [('a',seed+5),('b',seed)]:
                rows.append(dict(seed=seed,regime='normal',steps=10,maker_bps=0,regime_length=100,initial_reference=10000,strategy=name,pnl=pnl))
        x=paired_cluster_interval(rows,'a','b',100)
        self.assertEqual(x['bootstrap_95_interval'],[5,5]); self.assertEqual(x['wins'],3)
        with self.assertRaises(ValueError): paired_cluster_interval(rows[:-1],'a','b')
        with self.assertRaises(ValueError): paired_cluster_interval(rows+[rows[0]],'a','b')
