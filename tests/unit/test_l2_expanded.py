import unittest
from aegis_mm.l2_expanded import assess
from aegis_mm.l2_multiday import plan
from aegis_mm.l2_cycle import NAMES
from aegis_mm.l2_portfolio import USD_UNITS


def fixture():
    sessions=[]
    for dt in plan('full'):
        rows=[]
        for n in NAMES:
            good=n=='cycle_discount_3bps'
            rows.append(dict(strategy=n,liquidated_units=USD_UNITS if good else 0,paired_atoms=100000 if good else 0,maker_fee_units=100 if good else 0,realized_gross_units=USD_UNITS if good else 0,halt=None,counts={'fills':4 if good else 0}))
        sessions.append({'hour':dt.isoformat(),'results':rows})
    return sessions

class ExpandedTests(unittest.TestCase):
    def test_full_nomination(self):
        coverage,checks,name=assess(fixture(),[]);self.assertEqual(list(coverage.values()),[24]*3);self.assertEqual(name,'cycle_discount_3bps');self.assertTrue(checks[name]['eligible'])
    def test_data_quality_exclusion(self):
        s=fixture();h=s.pop(0)['hour'];coverage,_,name=assess(s,[{'hour':h,'reason':'invalid trade continuity'}]);self.assertEqual(coverage['2026-11-01'],23);self.assertEqual(name,'cycle_discount_3bps')
    def test_coverage_gate(self):
        s=fixture();e=[{'hour':x['hour'],'reason':'missing initial snapshot'} for x in s[:7]];_,_,n=assess(s[7:],e);self.assertIsNone(n)
    def test_no_silent_omissions(self):
        with self.assertRaises(ValueError):assess(fixture()[1:],[])
    def test_no_pnl_based_exclusion(self):
        s=fixture();h=s.pop(0)['hour']
        with self.assertRaises(ValueError):assess(s,[{'hour':h,'reason':'negative PnL'}])
    def test_no_holdout_or_duplicate(self):
        s=fixture();s[0]['hour']='2026-11-06T00:00:00+00:00'
        with self.assertRaises(ValueError):assess(s,[])
        s=fixture();s[0]['hour']=s[1]['hour']
        with self.assertRaises(ValueError):assess(s,[])
    def test_incomplete_liquidation_and_no_trade(self):
        s=fixture();next(r for r in s[0]['results'] if r['strategy']=='cycle_discount_3bps')['liquidated_units']=None
        self.assertIsNone(assess(s,[])[2]);s[0]['results'][0]['counts']['fills']=1
        with self.assertRaises(ValueError):assess(s,[])

if __name__=='__main__':unittest.main()
