"""Independent, single-writer risk gate. Monetary limits use integer ledger units.

A halt is latched for the session. It cancels outstanding candidate quotes and
prevents new ones; it does not guarantee a bound on mark-to-market losses.
"""
from dataclasses import dataclass
from .domain import MarketSnapshot, OrderIntent, Side, require_int
from .ledger import MONEY_SCALE
from .order_book import RestingOrder


@dataclass(frozen=True, slots=True)
class RiskPolicy:
    max_loss_units: int = 20_000 * MONEY_SCALE
    max_drawdown_units: int = 20_000 * MONEY_SCALE
    max_position_notional_units: int = 1_000_000 * MONEY_SCALE
    max_resting_side_notional_units: int = 1_000_000 * MONEY_SCALE
    max_price_distance_ticks: int = 100
    max_proposals: int = 32

    def __post_init__(self):
        for name in self.__dataclass_fields__:
            require_int(name, getattr(self, name), 1)


class RiskGate:
    """Authoritative gate: consumes exchange state, not strategy-supplied risk data."""
    def __init__(self, policy: RiskPolicy, position_limit: int, max_order_size: int,
                 initial_equity_units: int):
        if not isinstance(policy, RiskPolicy):
            raise ValueError('invalid risk policy')
        for name, value in (('position_limit', position_limit), ('max_order_size', max_order_size),
                            ('initial_equity_units', initial_equity_units)):
            require_int(name, value, 1)
        self.policy = policy
        self.position_limit = position_limit
        self.max_order_size = max_order_size
        self.initial_equity_units = initial_equity_units
        self.peak_equity_units = initial_equity_units
        self.halt_reason: str | None = None
        self.last_step = -1
        self.last_sequence = -1
        self.reference_ticks = 0
        self._step_open = False

    def halt(self, reason: str) -> None:
        if self.halt_reason is None:
            self.halt_reason = reason

    def mark(self, position: int, reference_ticks: int, equity_units: int) -> None:
        require_int('reference_ticks', reference_ticks, 1)
        if type(position) is not int or type(equity_units) is not int:
            raise ValueError('invalid account state')
        self.peak_equity_units = max(self.peak_equity_units, equity_units)
        if abs(position) > self.position_limit:
            self.halt('position_limit_breach')
        elif abs(position) * reference_ticks * MONEY_SCALE > self.policy.max_position_notional_units:
            self.halt('position_notional_breach')
        elif self.initial_equity_units - equity_units >= self.policy.max_loss_units:
            self.halt('loss_limit')
        elif self.peak_equity_units - equity_units >= self.policy.max_drawdown_units:
            self.halt('drawdown_limit')

    def begin(self, step: int, market: MarketSnapshot, reference_ticks: int,
              position: int, equity_units: int) -> bool:
        require_int('step', step)
        if not isinstance(market, MarketSnapshot):
            raise ValueError('invalid market')
        if step != self.last_step + 1 or market.sequence <= self.last_sequence:
            self.halt('stale_or_missing_market')
            self._step_open = False
            return False
        self.last_step, self.last_sequence = step, market.sequence
        self.reference_ticks = reference_ticks
        self.mark(position, reference_ticks, equity_units)
        self._step_open = (market.best_bid is not None and market.best_ask is not None)
        return self._step_open and self.halt_reason is None

    def reject_reason(self, step: int, order: OrderIntent, market: MarketSnapshot,
                      position: int, live: tuple[RestingOrder, ...]) -> str | None:
        """Evaluate the current book immediately before submission. No reservations
        are inferred from rejected orders; live orders include partial remainders.
        """
        if self.halt_reason:
            return 'halted'
        if step != self.last_step or market.sequence < self.last_sequence:
            self.halt('stale_or_missing_market')
            return 'stale_market'
        self.last_sequence = market.sequence
        if not self._step_open or market.best_bid is None or market.best_ask is None:
            return 'one_sided_market'
        if order.quantity > self.max_order_size:
            return 'order_size'
        if abs(order.price_ticks - self.reference_ticks) > self.policy.max_price_distance_ticks:
            return 'price_collar'
        if ((order.side is Side.BUY and order.price_ticks >= market.best_ask) or
            (order.side is Side.SELL and order.price_ticks <= market.best_bid)):
            return 'would_cross'
        same = [o for o in live if o.side is order.side]
        reserved = sum(o.remaining for o in same)
        projected = position + order.side.sign * (reserved + order.quantity)
        if abs(projected) > self.position_limit:
            return 'position_headroom'
        if abs(projected) * self.reference_ticks * MONEY_SCALE > self.policy.max_position_notional_units:
            return 'position_notional'
        notional = (sum(o.remaining * o.price_ticks for o in same) + order.quantity * order.price_ticks) * MONEY_SCALE
        if notional > self.policy.max_resting_side_notional_units:
            return 'resting_notional'
        return None

    def verify_exposure(self, position: int, live: tuple[RestingOrder, ...]) -> None:
        """Worst possible one-sided fills: never net buy and sell reservations."""
        if abs(position) > self.position_limit:
            raise AssertionError('position limit violated')
        for side in Side:
            outstanding = sum(o.remaining for o in live if o.side is side)
            if side.sign * position + outstanding > self.position_limit:
                raise AssertionError('reserved position limit violated')
        if self.halt_reason is not None and live:
            raise AssertionError('halted candidate has resting orders')
