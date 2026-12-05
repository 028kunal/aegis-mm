import unittest
from datetime import timedelta
from aegis_mm.l2_multiday import plan
from aegis_mm.l2_pilot_recovery import candidates,recover_slot

class PilotRecoveryTests(unittest.TestCase):
    def setUp(self): self.slot=plan('pilot')[3]; self.log=[]
    def test_fixed_same_day_candidates(self):
        all_hours=[h for s in plan('pilot') for h in candidates(s)]
        self.assertEqual(len(set(all_hours)),27)
        self.assertTrue(all(h.day in (1,2,3) for h in all_hours))
        self.assertEqual([h.hour for h in candidates(self.slot)],[4,5,6])
        with self.assertRaises(ValueError): candidates(self.slot+timedelta(days=10))
    def test_original_pass_even_if_score_negative(self):
        data=({'negative_score':-100}, {}, True)
        chosen,result=recover_slot(self.slot,lambda _:data,lambda _:self.fail(),self.log.append)
        self.assertEqual(chosen,self.slot); self.assertIs(result,data); self.assertTrue(self.log[0]['cached'])
    def test_fallback_on_confirmed_integrity_only(self):
        def load(dt):
            if dt==self.slot: raise ValueError('invalid trade continuity')
            return ({},{},False)
        chosen,_=recover_slot(self.slot,load,lambda _:{'strict_probe_pass':False,'trade_id_gaps':1},self.log.append)
        self.assertEqual(chosen,self.slot+timedelta(hours=1))
        self.assertEqual([x['status'] for x in self.log],['rejected_trade_integrity','accepted'])
    def test_unexplained_failure_blocks(self):
        def fail(_): raise ValueError('invalid trade continuity')
        with self.assertRaisesRegex(ValueError,'not explained'): recover_slot(self.slot,fail,lambda _:{'strict_probe_pass':True},self.log.append)
    def test_unrelated_error_blocks(self):
        def fail(_): raise ValueError('cache integrity mismatch')
        with self.assertRaisesRegex(ValueError,'cache integrity'): recover_slot(self.slot,fail,lambda _:self.fail(),self.log.append)
    def test_exhaustion_bounded(self):
        def fail(_): raise ValueError('invalid trade continuity')
        with self.assertRaisesRegex(ValueError,'all three'): recover_slot(self.slot,fail,lambda _:{'strict_probe_pass':False},self.log.append)
        self.assertEqual(len(self.log),3)
