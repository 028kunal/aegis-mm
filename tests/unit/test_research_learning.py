import unittest
from copy import deepcopy
from aegis_mm.research.learning import N, label_events, validate, fit, evaluate, solve, sigmoid
from aegis_mm.domain import Side
from aegis_mm.l2 import Depth
from aegis_mm.queue_replay import TapeTrade
from aegis_mm.quote_ev import Config, NS


def dataset():
    rows=[]
    for i in range(200):
        x=(float(i%2),)+(0.,)*(N-1)
        f=10 if i%2 and i%5 else 0
        rows.append(dict(ts=i,x=x,quantity=10,filled=f,ambiguous=False,activated=True,missing=False,net=2. if f else None,markout=4. if f else None))
    return rows

class LearningTests(unittest.TestCase):
    def test_logistic_monotonic(self):
        self.assertLess(sigmoid(-2),sigmoid(2))
    def test_ridge_solver(self):
        self.assertEqual(solve([[2.,0.],[0.,4.]],[4.,8.]),(2.,2.))
    def test_fitting_deterministic(self):
        rows=dataset();self.assertEqual(fit(rows,(0,)),fit(rows,(0,)))
    def test_learning_increment(self):
        rows=dataset();m=fit(rows,(0,));base=fit(rows,())
        self.assertGreater(m.predict(rows[1]['x'])['p_fill'],m.predict(rows[0]['x'])['p_fill'])
        self.assertLess(evaluate(m,rows)['brier'],evaluate(base,rows)['brier'])
    def test_conditional_edge_and_ev(self):
        rows=dataset();m=fit(rows,(0,));p=m.predict(rows[1]['x'])
        self.assertAlmostEqual(p['conditional_net_bps'],2.)
        self.assertAlmostEqual(p['ev_bps'],p['p_fill']*p['conditional_fraction']*2)
    def test_no_training_mutation(self):
        rows=dataset();before=deepcopy(rows);fit(rows,(0,));self.assertEqual(rows,before)
    def test_invalid_support(self):
        with self.assertRaises(ValueError):fit(dataset()[:10])
    def test_invalid_features(self):
        rows=dataset();rows[0]['x']=(float('nan'),)*N
        with self.assertRaises(ValueError):validate(rows)
    def test_no_fill_has_no_label(self):
        rows=dataset();rows[0]['net']=0
        with self.assertRaises(ValueError):validate(rows)
    def test_missing_selected_not_zero(self):
        rows=dataset();m=fit(rows,());rows[1]['missing']=True;rows[1]['net']=None
        s=evaluate(m,rows);self.assertEqual(s['selected_missing'],1);self.assertIsNone(s['selected_observed_ev_bps'])
    def test_prediction_normalization_is_frozen(self):
        rows=dataset();m=fit(rows,(0,));before=m.means;evaluate(m,rows);self.assertEqual(m.means,before)
    def test_causal_label(self):
        def book(t,i):return Depth(t,i,((100,10),(99,10)),((102,10),(103,10)))
        events=[book(i*NS,i) for i in range(6)]
        events += [book(5*NS+2_000_000,6),TapeTrade(5*NS+3_000_000,1,Side.SELL,100,20),book(5*NS+103_000_000,7),book(6*NS+3_000_000,8),book(7*NS,9),book(8*NS,10),book(9*NS,11),book(10*NS+3_000_000,12),book(11*NS,13)]
        rows=label_events(events,0,13*NS,Config(quantity=10));validate(rows)
        self.assertEqual(len(rows),4);self.assertEqual(sum(r['filled'] for r in rows),10)
        r=next(r for r in rows if r['filled']);self.assertEqual(r['ts'],5*NS);self.assertAlmostEqual(r['net'],-2);self.assertFalse(r['missing'])
    def test_negative_edge_abstention(self):
        rows=dataset()
        for r in rows:
            if r['filled']:r['net']=-2.
        s=evaluate(fit(rows,()),rows);self.assertEqual(s['selected_attempts'],0);self.assertIsNone(s['selected_observed_ev_bps'])
