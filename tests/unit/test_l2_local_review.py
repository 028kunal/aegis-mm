"""Synthetic-only tests for local saved-report reconciliation."""
import importlib.util
from pathlib import Path
import unittest
from copy import deepcopy

path=Path(__file__).resolve().parents[2]/'scripts'/'review_l2.py'
spec=importlib.util.spec_from_file_location('review_l2',path)
review=importlib.util.module_from_spec(spec);spec.loader.exec_module(review)


def fixture():
    rows=[]
    for n in review.NAMES:
        rows.append(dict(strategy=n, marked_units=0, liquidated_units=0, realized_gross_units=0, unrealized_units=0,maker_fee_units=0,liquidation_fee_units=0,buy_atoms=0,sell_atoms=0,paired_atoms=0,terminal_position_atoms=0,remaining_liquidation_atoms=0,max_position_atoms=0,max_drawdown_units=0,ambiguous_orders=0,counts={},halt=None))
    summary={n:dict(hours=72,liquidated_net_usdt=0.,marked_net_usdt=0.,realized_gross_usdt=0.,maker_fees_usdt=0.,liquidation_fees_usdt=0.,positive_hours=0,two_sided_hours=0,paired_btc=0.,fills=0,quotes=0,halts=0,ambiguous_orders=0,incomplete_liquidations=0,max_drawdown_usdt=0.,max_position_btc=0.) for n in review.NAMES}
    gates=dict(coverage_at_least_18_hours_each_day=True,positive_liquidated_net=False,positive_at_least_two_days=False,paired_every_day=False,at_least_100_fill_events=False,at_least_0_01_btc_paired=False,positive_conservative_paired_net=False,no_halts_or_incomplete_liquidations=True)
    checks={n:dict(checks=gates.copy(),eligible=False,daily_net_units=dict.fromkeys(review.DAYS,0),liquidated_net_units=0,paired_net_lower_bound_units=0,paired_atoms=0,fill_events=0) for n in review.NAMES if n.startswith('cycle_discount_')}
    return dict(sessions=[dict(hour=h,results=deepcopy(rows)) for h in sorted(review.HOURS)],excluded=[],coverage=dict.fromkeys(review.DAYS,24),experiment=dict(config=dict(position_limit=500000)),summary=summary,selection_checks=checks,calibration_nomination=None)

class LocalReviewTests(unittest.TestCase):
    def test_reconciles_and_renders(self):
        f=fixture();s,c,d,n=review.reconcile(f);self.assertIsNone(n);self.assertIn('NO CANDIDATE QUALIFIED',review.render(f,s,c,d,n,'abc'))
    def test_bad_summary(self):
        f=fixture();f['summary']['fixed_bbo']['liquidated_net_usdt']=1
        with self.assertRaisesRegex(ValueError,'summary'):review.reconcile(f)
    def test_bad_gates(self):
        f=fixture();f['selection_checks']['cycle_discount_3bps']['eligible']=True
        with self.assertRaisesRegex(ValueError,'gates'):review.reconcile(f)
    def test_bad_inventory(self):
        f=fixture();f['sessions'][0]['results'][1]['buy_atoms']=1
        with self.assertRaisesRegex(ValueError,'inventory'):review.reconcile(f)
    def test_duplicate_hour(self):
        f=fixture();f['sessions'][0]=f['sessions'][1]
        with self.assertRaisesRegex(ValueError,'planned hours'):review.reconcile(f)
    def test_bad_marked_pnl(self):
        f=fixture();f['sessions'][0]['results'][1]['marked_units']=1
        with self.assertRaisesRegex(ValueError,'marked PnL'):review.reconcile(f)
    def test_bad_nomination(self):
        f=fixture();f['calibration_nomination']='cycle_discount_3bps'
        with self.assertRaisesRegex(ValueError,'nomination'):review.reconcile(f)

if __name__=='__main__':unittest.main()
