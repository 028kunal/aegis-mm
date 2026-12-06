import sys
from pathlib import Path
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'benchmarks'))
from mock_operational_validation import audit_fills, disposition, extended, fault_trial
from aegis_mm.domain import MarketSnapshot, OrderIntent, Side
from aegis_mm.ledger import MONEY_SCALE
from aegis_mm.live.mock import MockVenue
from aegis_mm.live.oms import Order


class OperationalTests(unittest.TestCase):
    def venue_with_fill(self):
        initial=1000*MONEY_SCALE
        venue=MockVenue(initial)
        venue.market=MarketSnapshot(1,99,101,10,10)
        venue.submit(1,Order('order-1',OrderIntent(Side.BUY,99,2)))
        venue.fill(2,'order-1',1)
        return venue,initial

    def test_independent_ledger(self):
        venue,initial=self.venue_with_fill()
        result=audit_fills(venue,initial)
        self.assertEqual(result,dict(cash=initial-99*MONEY_SCALE-99,position=1,fees=99,fills=1))

    def test_duplicate_execution_refused(self):
        venue,initial=self.venue_with_fill()
        venue._reports.append(venue._reports[-1])
        with self.assertRaisesRegex(RuntimeError,'duplicate execution'):
            audit_fills(venue,initial)

    def test_financial_mismatch_refused(self):
        venue,initial=self.venue_with_fill()
        venue.cash_units+=1
        with self.assertRaisesRegex(RuntimeError,'ledger mismatch'):
            audit_fills(venue,initial)

    def test_disposition_distinguishes_inventory(self):
        snap=dict(shutdown_clean=True,halt_reason='end',flat=True)
        self.assertEqual(disposition(snap),'MOCK_SHUTDOWN_VERIFIED')
        self.assertEqual(disposition(dict(snap,flat=False)),'NO_GO_RESIDUAL_INVENTORY')
        self.assertEqual(disposition(dict(snap,halt_reason=None)),'NO_GO_UNRESOLVED_ORDERS_OR_SESSION')
        self.assertEqual(disposition(dict(snap,shutdown_clean=False)),'NO_GO_UNRESOLVED_ORDERS_OR_SESSION')

    def test_extended_replay(self):
        with tempfile.TemporaryDirectory() as folder:
            result=extended(folder,4,0)
        self.assertEqual(result['observations'],4)
        self.assertEqual(result['independent_fill_count'],4)
        self.assertEqual(result['shutdown'],'MOCK_SHUTDOWN_VERIFIED')
        self.assertIsNone(result['scheduling_lateness'])

    def test_partial_fill_residual(self):
        with tempfile.TemporaryDirectory() as folder:
            result=fault_trial(folder,'partial_race',2,3)
        self.assertTrue(result['clean_orders'])
        self.assertEqual(result['position'],1)
        self.assertEqual(result['disposition'],'NO_GO_RESIDUAL_INVENTORY')

    def test_permanent_disconnect_no_go(self):
        with tempfile.TemporaryDirectory() as folder:
            result=fault_trial(folder,'disconnected',25,35)
        self.assertFalse(result['clean_orders'])
        self.assertTrue(result['restart_preserved'])
        self.assertEqual(result['disposition'],'NO_GO_UNRESOLVED_ORDERS_OR_SESSION')
