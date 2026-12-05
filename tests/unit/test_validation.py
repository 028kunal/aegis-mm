import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from copy import deepcopy
from aegis_mm.dashboard import build_payload
from aegis_mm.validation import metric_check, session_check, terminal_check, group_check
from aegis_mm.evaluation import run_case, summarize
from aegis_mm.market_tape import Regime

class ValidationTests(unittest.TestCase):
    def test_actual_replay_and_tampered_summary(self):
        with TemporaryDirectory() as tmp:
            p=build_payload(Path(tmp),steps=5)
        self.assertEqual(session_check(p['sessions'],p['config']),40)
        p['sessions']['mixed']['fixed']['summary']['pnl']+=1
        with self.assertRaisesRegex(ValueError,'summary mismatch'): session_check(p['sessions'],p['config'])
    def test_missing_evidence_not_pass(self):
        with TemporaryDirectory() as tmp:
            p=build_payload(Path(tmp),steps=2)
        self.assertTrue(any(x['status']=='NOT VERIFIED' and 'holdout' in x['name'] for x in p['validation']['checks']))
    def test_recomputed_summary_and_tampering(self):
        rows=[run_case(s,Regime.NORMAL,10,'fixed') for s in (4,17)]
        summary=summarize(rows)
        self.assertEqual(metric_check(rows,summary)['runs'],2)
        summary['mean_pnl']+=1
        with self.assertRaisesRegex(ValueError,'mean_pnl'): metric_check(rows,summary)
    def test_duplicate_case_rejected(self):
        row=run_case(4,Regime.NORMAL,10,'fixed')
        with self.assertRaisesRegex(ValueError,'duplicate'): group_check([row,row],{'fixed':summarize([row,row])},['fixed'],[4,17],['normal'],0,10)
    def test_terminal_accounting_and_tamper(self):
        r=dict(symbol='AAPL',window='test',strategy='test',pnl_usd=.000007,gross_usd=.000009,fees_usd=.000002,drawdown_usd=.000003,financial=dict(pnl_units=7,fees_units=2,volume=4,final_position=0,max_abs_position=2,max_drawdown_units=3),terminal=dict(realized_gross_units=9,open_gross_units=0,fees_units=2,bought=2,sold=2,closed_pairs=2))
        self.assertEqual(terminal_check([r]),1)
        r['terminal']['closed_pairs']=0
        with self.assertRaisesRegex(ValueError,'paired-share'): terminal_check([r])
