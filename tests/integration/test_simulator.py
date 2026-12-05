from dataclasses import fields
import unittest

from aegis_mm.domain import OrderIntent, Side
from aegis_mm.ledger import FeeSchedule
from aegis_mm.market_tape import Regime, TapeConfig, generate_tape
from aegis_mm.simulator import FixedSpread, Observation, SimulationConfig, Simulator


class NoQuotes:
    def quote(self, observation):
        return ()


class SimulatorTests(unittest.TestCase):
    def test_tape_reproducibility(self):
        cfg = TapeConfig(300, 9)
        self.assertEqual(tuple(generate_tape(cfg)), tuple(generate_tape(cfg)))
        self.assertNotEqual(tuple(generate_tape(cfg)), tuple(generate_tape(TapeConfig(300, 10))))

    def test_tape_continuity_and_validity(self):
        for regime in Regime:
            previous = 100
            for f in generate_tape(TapeConfig(300, 4, regime, 100)):
                self.assertEqual(f.reference_ticks, previous)
                self.assertGreaterEqual(f.next_reference_ticks, 50)
                self.assertGreater(f.reference_ticks - f.half_spread - 4, 0)
                self.assertLess(f.competitor_improvement, f.half_spread)
                for flow in f.flow:
                    self.assertGreater(flow.quantity, 0)
                    self.assertGreater(flow.limit_ticks, 0)
                    if flow.informed:
                        self.assertEqual(flow.side.sign, 1 if f.next_reference_ticks > f.reference_ticks else -1)
                        self.assertGreater((f.next_reference_ticks - flow.limit_ticks) * flow.side.sign, 0)
                previous = f.next_reference_ticks

    def test_no_quotes_no_pnl(self):
        result = Simulator(SimulationConfig(TapeConfig(100, 42))).run(NoQuotes())
        self.assertEqual(result.final_pnl_units, 0)
        self.assertEqual(result.final_position, 0)
        self.assertEqual(result.total_agent_volume, 0)
        self.assertEqual(result.max_drawdown_units, 0)
        self.assertGreater(result.total_fills, 0)

    def test_repeatable_simulation(self):
        sim = Simulator(SimulationConfig(TapeConfig(250, 17)))
        self.assertEqual(sim.run(FixedSpread()), sim.run(FixedSpread()))

    def test_same_reference_path_for_different_strategies(self):
        sim = Simulator(SimulationConfig(TapeConfig(250, 17)))
        a, b = sim.run(FixedSpread()), sim.run(NoQuotes())
        self.assertEqual([(r.reference_ticks, r.next_reference_ticks, r.regime) for r in a.records],
                         [(r.reference_ticks, r.next_reference_ticks, r.regime) for r in b.records])
        self.assertGreater(a.total_agent_volume, 0)

    def test_observation_causal(self):
        class Recorder:
            observations = []
            def quote(self, obs):
                self.observations.append(obs)
                return FixedSpread().quote(obs)
        agent = Recorder()
        result = Simulator(SimulationConfig(TapeConfig(100, 123))).run(agent)
        names = {f.name for f in fields(Observation)}
        self.assertTrue(names.isdisjoint({"regime", "next_reference_ticks", "flow", "informed", "informed_agent_volume"}))
        for i, obs in enumerate(agent.observations):
            self.assertEqual(obs.reference_ticks, result.records[i].reference_ticks)
            if i:
                prev = result.records[i-1]
                self.assertEqual(obs.previous_signed_volume, prev.signed_market_volume)
                self.assertEqual(obs.previous_agent_markout_units, prev.agent_markout_units)
                self.assertEqual(obs.equity_units, prev.equity_units)
            else:
                self.assertEqual(obs.previous_total_volume, 0)

    def test_all_scenarios_and_position_invariant(self):
        for regime in Regime:
            with self.subTest(regime=regime):
                c = SimulationConfig(TapeConfig(350, 22, regime), position_limit=12, verify_every=1)
                r = Simulator(c).run(FixedSpread(size=8, position_limit=12))
                self.assertTrue(all(abs(x.position) <= 12 for x in r.records))
                self.assertEqual(r.total_agent_volume, sum(x.agent_volume for x in r.records))
                self.assertEqual(r.total_informed_agent_volume, sum(x.informed_agent_volume for x in r.records))
                self.assertEqual(r.total_agent_markout_units, sum(x.agent_markout_units for x in r.records))
                self.assertEqual(r.final_pnl_units, r.records[-1].equity_units - c.initial_cash_units)
                self.assertEqual(r.max_drawdown_units, max(x.drawdown_units for x in r.records))

    def test_aggregate_exposure_admission(self):
        class Flood:
            def quote(self, obs):
                return tuple(OrderIntent(Side.BUY, obs.market.best_ask - 1, 6) for _ in range(5))
        r = Simulator(SimulationConfig(TapeConfig(100, 7), position_limit=10, verify_every=1)).run(Flood())
        self.assertTrue(all(x.quoted_orders <= 1 and x.rejected_orders >= 4 for x in r.records))
        self.assertTrue(all(abs(x.position) <= 10 for x in r.records))

    def test_crossing_and_oversized_quotes_rejected(self):
        class Bad:
            def quote(self, obs):
                return (OrderIntent(Side.BUY, obs.market.best_ask, 1),
                        OrderIntent(Side.SELL, obs.market.best_ask, 11))
        r = Simulator(SimulationConfig(TapeConfig(20, 8))).run(Bad())
        self.assertEqual(r.total_rejected_orders, 40)
        self.assertEqual(r.total_agent_volume, 0)

    def test_maker_fee_accounting(self):
        c = SimulationConfig(TapeConfig(150, 4), fees=FeeSchedule(2, 3))
        r = Simulator(c).run(FixedSpread())
        self.assertGreater(r.total_agent_volume, 0)
        self.assertGreater(r.fees_units, 0)
        self.assertEqual(r.fees_units, r.records[-1].fees_units)

    def test_informed_flow_reaches_candidate(self):
        r = Simulator(SimulationConfig(TapeConfig(500, 28, Regime.TOXIC))).run(FixedSpread())
        self.assertGreater(r.total_informed_agent_volume, 0)
        self.assertGreaterEqual(r.total_agent_volume, r.total_informed_agent_volume)
        # Informed executions each have negative maker markout by construction;
        # aggregate markout also contains unrelated noise flow, so no fixed sign assertion.

    def test_invalid_configuration_and_strategy(self):
        with self.assertRaises(ValueError):
            TapeConfig(0)
        with self.assertRaises(ValueError):
            TapeConfig(regime="toxic")
        with self.assertRaises(ValueError):
            SimulationConfig(position_limit=0)
        class Invalid:
            def quote(self, obs):
                return [OrderIntent(Side.BUY, 1, 1)]
        with self.assertRaises(ValueError):
            Simulator(SimulationConfig(TapeConfig(1))).run(Invalid())
