"""Single-writer exchange simulation with a restricted, causal agent interface.

Every step: cancel previous quotes; refresh public liquidity; expose an immutable
observation; admit passive candidate quotes; execute private incoming order flow;
mark at the next reference. Cancel/replace is synchronous (zero network latency).
"""
from dataclasses import dataclass
from typing import Protocol

from .domain import MarketSnapshot, OrderIntent, Side, require_int
from .ledger import DrawdownTracker, ExecutionLedger, FeeSchedule, MONEY_SCALE
from .market_tape import TapeConfig, generate_tape
from .order_book import OrderBook, OrderResult

AGENT = "candidate"
PROVIDER = "liquidity_provider"
COMPETITOR = "competing_maker"
NOISE = "noise_trader"
INFORMED = "informed_trader"


@dataclass(frozen=True, slots=True)
class Observation:
    """Only information observable BEFORE the current step's incoming flow."""
    step: int
    market: MarketSnapshot
    reference_ticks: int
    position: int
    cash_units: int
    equity_units: int
    previous_signed_volume: int
    previous_total_volume: int
    previous_agent_signed_volume: int = 0
    previous_agent_markout_units: int = 0


class Strategy(Protocol):
    def quote(self, observation: Observation) -> tuple[OrderIntent, ...]: ...


@dataclass(frozen=True, slots=True)
class SimulationConfig:
    tape: TapeConfig = TapeConfig()
    position_limit: int = 50
    max_order_size: int = 10
    initial_cash_units: int = 100_000 * MONEY_SCALE
    fees: FeeSchedule = FeeSchedule(maker_bps=0, taker_bps=1)
    verify_every: int = 100

    def __post_init__(self) -> None:
        if not isinstance(self.tape, TapeConfig) or not isinstance(self.fees, FeeSchedule):
            raise ValueError("invalid tape or fees")
        for name in ("position_limit", "max_order_size", "initial_cash_units", "verify_every"):
            require_int(name, getattr(self, name), 1)


@dataclass(frozen=True, slots=True)
class StepRecord:
    step: int
    reference_ticks: int
    next_reference_ticks: int
    regime: str  # evaluation only; not supplied to strategy
    position: int
    equity_units: int
    pnl_units: int
    drawdown_units: int
    quoted_orders: int
    rejected_orders: int
    market_volume: int
    signed_market_volume: int
    agent_volume: int
    agent_signed_volume: int
    informed_agent_volume: int
    agent_markout_units: int
    fees_units: int


@dataclass(frozen=True, slots=True)
class SimulationResult:
    records: tuple[StepRecord, ...]
    final_pnl_units: int
    final_position: int
    max_drawdown_units: int
    total_fills: int
    total_agent_volume: int
    total_informed_agent_volume: int
    total_agent_markout_units: int
    total_rejected_orders: int
    fees_units: int


class FixedSpread:
    """Simple passive baseline; clips quantities to inventory headroom."""
    def __init__(self, half_spread: int = 2, size: int = 5, position_limit: int = 50):
        for name, value in (("half_spread", half_spread), ("size", size), ("position_limit", position_limit)):
            require_int(name, value, 1)
        self.half_spread, self.size, self.position_limit = half_spread, size, position_limit

    def quote(self, observation: Observation) -> tuple[OrderIntent, ...]:
        market = observation.market
        if market.best_bid is None or market.best_ask is None:
            return ()
        bid = min(observation.reference_ticks - self.half_spread, market.best_ask - 1)
        ask = max(observation.reference_ticks + self.half_spread, market.best_bid + 1)
        orders = []
        for side, price in ((Side.BUY, bid), (Side.SELL, ask)):
            qty = min(self.size, self.position_limit - side.sign * observation.position)
            if qty > 0 and price > 0:
                orders.append(OrderIntent(side, price, qty))
        return tuple(orders)


class Simulator:
    """Fresh book and ledger each run; strategy state is owned by the caller."""
    def __init__(self, config: SimulationConfig = SimulationConfig()):
        if not isinstance(config, SimulationConfig):
            raise ValueError("invalid simulation configuration")
        self.config = config

    def run(self, strategy: Strategy) -> SimulationResult:
        c = self.config
        book = OrderBook()
        ledger = ExecutionLedger({owner: c.initial_cash_units for owner in
                                  (AGENT, PROVIDER, COMPETITOR, NOISE, INFORMED)}, c.fees)
        drawdown = DrawdownTracker(c.initial_cash_units)
        records: list[StepRecord] = []
        prev_signed = prev_total = prev_agent_signed = prev_markout = 0
        agent_volume = informed_volume = total_markout = rejected_total = 0

        def submit(owner: str, order: OrderIntent, *, passive: bool) -> OrderResult:
            result = book.submit(owner, order, post_only=passive, ioc=not passive)
            for fill in result.fills:
                if not ledger.record(fill):
                    raise AssertionError("unexpected duplicate execution")
            return result

        for frame in generate_tape(c.tape):
            for order in book.active_orders():
                if not book.cancel(order.owner, order.order_id):
                    raise AssertionError("failed cancellation")
            ref = frame.reference_ticks
            for side, depth in ((Side.BUY, frame.bid_depth), (Side.SELL, frame.ask_depth)):
                for level in range(3):
                    price = ref - side.sign * (frame.half_spread + 2 * level)
                    submit(PROVIDER, OrderIntent(side, price, depth * (level + 1)), passive=True)
                price = ref - side.sign * (frame.half_spread - frame.competitor_improvement)
                submit(COMPETITOR, OrderIntent(side, price, frame.competitor_depth), passive=True)

            account = ledger.account(AGENT)
            obs = Observation(frame.step, book.snapshot(), ref, account.position,
                              account.cash_units, account.equity_units(2 * ref), prev_signed,
                              prev_total, prev_agent_signed, prev_markout)
            proposals = strategy.quote(obs)
            if not isinstance(proposals, tuple) or any(not isinstance(o, OrderIntent) for o in proposals):
                raise ValueError("strategy must return a tuple of OrderIntent")
            # Minimal admission guard; full risk policy is a separate later module.
            # Validate aggregate same-side exposure, not just each quote independently.
            accepted = rejected = 0
            reserved = {side: 0 for side in Side}
            for order in proposals:
                headroom = c.position_limit - order.side.sign * account.position
                if order.quantity > c.max_order_size or reserved[order.side] + order.quantity > headroom:
                    rejected += 1
                    continue
                result = submit(AGENT, order, passive=True)
                if result.fills:
                    raise AssertionError("passive candidate order took liquidity")
                if result.resting:
                    reserved[order.side] += result.resting
                    accepted += 1
                else:
                    rejected += 1
            step_vol = signed_vol = step_agent = agent_signed = step_informed = markout = 0
            for flow in frame.flow:
                owner = INFORMED if flow.informed else NOISE
                result = submit(owner, OrderIntent(flow.side, flow.limit_ticks, flow.quantity), passive=False)
                for fill in result.fills:
                    step_vol += fill.quantity
                    signed_vol += fill.taker_side.sign * fill.quantity
                    if fill.maker == AGENT:
                        step_agent += fill.quantity
                        signed = -fill.taker_side.sign * fill.quantity
                        agent_signed += signed
                        markout += signed * (frame.next_reference_ticks - fill.price_ticks) * MONEY_SCALE
                        if flow.informed:
                            step_informed += fill.quantity
                if abs(ledger.account(AGENT).position) > c.position_limit:
                    raise AssertionError("candidate position limit violated")
            account = ledger.account(AGENT)
            equity = account.equity_units(2 * frame.next_reference_ticks)
            current_drawdown = drawdown.update(equity)
            if frame.step % c.verify_every == 0 or frame.step == c.tape.steps - 1:
                book.verify_invariants()
                ledger.verify_invariants(2 * frame.next_reference_ticks)
            records.append(StepRecord(frame.step, ref, frame.next_reference_ticks, frame.regime.value,
                                      account.position, equity, account.pnl_units(2 * frame.next_reference_ticks),
                                      current_drawdown, accepted, rejected, step_vol, signed_vol, step_agent,
                                      agent_signed, step_informed, markout, account.fees_units))
            prev_signed, prev_total, prev_agent_signed, prev_markout = signed_vol, step_vol, agent_signed, markout
            agent_volume += step_agent
            informed_volume += step_informed
            total_markout += markout
            rejected_total += rejected
        # All quotes expire at the end of the simulation session; positions are marked,
        # not fictitiously liquidated at the mid. Liquidation cost is not included.
        for order in book.active_orders():
            book.cancel(order.owner, order.order_id)
        book.verify_invariants()
        final = records[-1]
        return SimulationResult(tuple(records), final.pnl_units, final.position, drawdown.max_drawdown_units,
                                ledger.fill_count, agent_volume, informed_volume, total_markout,
                                rejected_total, final.fees_units)
