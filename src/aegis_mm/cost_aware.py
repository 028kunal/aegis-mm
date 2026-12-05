"""Venue-cost-aware policy wrapper, independent of the exchange risk gate.

Enforces exact immediate midpoint edge after the maker fee. It does NOT promise
positive future markout or profit. Inventory-reducing quotes can optionally
sacrifice this edge, but their size is capped to avoid crossing through flat.
"""
from dataclasses import dataclass
from .domain import OrderIntent, Side, require_int
from .ledger import MONEY_SCALE
from .simulator import Observation, Strategy
from .strategy import AdaptiveMarketMaker, StrategyConfig


@dataclass(frozen=True, slots=True)
class CostPolicy:
    maker_bps: int = 0
    minimum_edge_ticks: int = 1
    price_collar_ticks: int = 100
    allow_reducing_exception: bool = True

    def __post_init__(self):
        require_int('maker_bps', self.maker_bps)
        if self.maker_bps >= MONEY_SCALE:
            raise ValueError('maker_bps must be below 10000')
        require_int('minimum_edge_ticks', self.minimum_edge_ticks)
        require_int('price_collar_ticks', self.price_collar_ticks, 1)
        if type(self.allow_reducing_exception) is not bool:
            raise ValueError('invalid exception flag')


def edge_numerator(side: Side, price: int, midpoint_x2: int, fee_bps: int) -> int:
    """Twice the per-unit net immediate markout, in exact ledger units."""
    return side.sign * (midpoint_x2 - 2*price)*MONEY_SCALE - 2*price*fee_bps


class CostAware:
    """Wrap any strategy with identical venue-cost constraints for fair comparison."""
    def __init__(self, base: Strategy, policy: CostPolicy = CostPolicy()):
        if not isinstance(policy, CostPolicy):
            raise ValueError('invalid cost policy')
        self.base, self.policy = base, policy
        self.last_adjustments = 0
        self.last_suppressed = 0

    def quote(self, o: Observation) -> tuple[OrderIntent, ...]:
        proposed = self.base.quote(o)
        if not isinstance(proposed, tuple) or any(not isinstance(q, OrderIntent) for q in proposed):
            raise ValueError('invalid proposals')
        self.last_adjustments = self.last_suppressed = 0
        m,p = o.market,self.policy
        if m.best_bid is None or m.best_ask is None:
            return ()
        mid2 = m.best_bid + m.best_ask
        target = 2*p.minimum_edge_ticks*MONEY_SCALE
        # Exact bound from  s*(mid2-2*price)*scale - 2*price*fee >= target.
        buy_max = (mid2*MONEY_SCALE-target)//(2*(MONEY_SCALE+p.maker_bps))
        den = 2*(MONEY_SCALE-p.maker_bps)
        sell_min = (mid2*MONEY_SCALE+target+den-1)//den
        reduction_remaining = abs(o.position)
        result = []
        for q in proposed:
            price,qty = q.price_ticks,q.quantity
            reducing = q.side.sign*o.position < 0
            if reducing and p.allow_reducing_exception and reduction_remaining:
                qty = min(qty,reduction_remaining)
                reduction_remaining -= qty
            else:
                price = min(price,buy_max) if q.side is Side.BUY else max(price,sell_min)
            price = min(price,m.best_ask-1) if q.side is Side.BUY else max(price,m.best_bid+1)
            if price <= 0 or abs(price-o.reference_ticks)>p.price_collar_ticks:
                self.last_suppressed += 1
                continue
            if (price,qty) != (q.price_ticks,q.quantity): self.last_adjustments += 1
            result.append(OrderIntent(q.side,price,qty))
        return tuple(result)


class AegisCostAware(CostAware):
    """Version 2 candidate: unchanged causal signals plus venue-cost controls."""
    def __init__(self, policy: CostPolicy = CostPolicy(), config: StrategyConfig = StrategyConfig()):
        super().__init__(AdaptiveMarketMaker(config),policy)
