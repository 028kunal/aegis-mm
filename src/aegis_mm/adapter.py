"""Venue-neutral quote proposal boundary, not a live order transport."""
from dataclasses import dataclass

from .domain import MarketSnapshot, OrderIntent, Side, require_int
from .order_book import RestingOrder
from .risk import RiskGate, RiskPolicy
from .simulator import Observation, Strategy


@dataclass(frozen=True, slots=True)
class QuoteBatch:
    orders: tuple[OrderIntent, ...] = ()
    rejections: tuple[str, ...] = ()
    halt_reason: str | None = None


class QuoteSession:
    """One serialized session, with trusted venue observations and cancel ACKs.

    Caller MUST confirm all prior orders have been cancelled and all fills
    reconciled before each call. Returned orders are proposals, not executions.
    No transport, authentication, reconciliation or live exchange API is provided.
    """
    def __init__(self, strategy: Strategy, initial_equity_units: int, *,
                 position_limit: int = 50, max_order_size: int = 10,
                 policy: RiskPolicy = RiskPolicy()):
        self.strategy = strategy
        self.gate = RiskGate(policy, position_limit, max_order_size, initial_equity_units)

    def _halt(self, reason: str) -> QuoteBatch:
        self.gate.halt(reason)
        return QuoteBatch(halt_reason=self.gate.halt_reason)

    def decide(self, observation: Observation, *, cancel_confirmed: bool) -> QuoteBatch:
        if self.gate.halt_reason:
            return QuoteBatch(halt_reason=self.gate.halt_reason)
        if cancel_confirmed is not True:
            return self._halt('unconfirmed_cancellation')
        o = observation
        try:
            if not isinstance(o, Observation) or not isinstance(o.market, MarketSnapshot):
                raise ValueError('invalid observation')
            require_int('step', o.step)
            require_int('reference_ticks', o.reference_ticks, 1)
            require_int('previous_total_volume', o.previous_total_volume)
            for name in ('position', 'cash_units', 'equity_units', 'previous_signed_volume',
                         'previous_agent_signed_volume', 'previous_agent_markout_units'):
                if type(getattr(o, name)) is not int:
                    raise ValueError('invalid integer observation')
            if abs(o.previous_signed_volume) > o.previous_total_volume:
                raise ValueError('inconsistent flow')
            if abs(o.previous_agent_signed_volume) > o.previous_total_volume:
                raise ValueError('inconsistent candidate flow')
            ready = self.gate.begin(o.step, o.market, o.reference_ticks, o.position, o.equity_units)
        except (TypeError, ValueError):
            return self._halt('invalid_observation')
        if not ready:
            return QuoteBatch(rejections=(() if self.gate.halt_reason else ('one_sided_market',)),
                              halt_reason=self.gate.halt_reason)
        try:
            proposals = self.strategy.quote(o)
            if not isinstance(proposals, tuple) or any(not isinstance(q, OrderIntent) for q in proposals):
                raise ValueError('invalid proposals')
        except Exception:
            return self._halt('strategy_failure')
        reservations: list[RestingOrder] = []
        accepted: list[OrderIntent] = []
        rejected: list[str] = []
        for q in proposals[:self.gate.policy.max_proposals]:
            reason = self.gate.reject_reason(o.step, q, o.market, o.position, tuple(reservations))
            if reason is None and any(r.side is not q.side and
                                      (q.price_ticks-r.price_ticks)*q.side.sign >= 0
                                      for r in reservations):
                reason = 'would_self_cross'
            if self.gate.halt_reason:
                return QuoteBatch(halt_reason=self.gate.halt_reason)
            if reason:
                rejected.append(reason)
                continue
            accepted.append(q)
            reservations.append(RestingOrder(len(accepted), 'candidate', q.side, q.price_ticks, q.quantity))
            self.gate.verify_exposure(o.position, tuple(reservations))
        if len(proposals) > self.gate.policy.max_proposals:
            rejected.append('proposal_limit')
        return QuoteBatch(tuple(accepted), tuple(rejected))
