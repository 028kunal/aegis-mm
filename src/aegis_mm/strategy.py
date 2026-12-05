"""Causal adaptive passive market maker and an inventory-only baseline.

All prices are ticks; monetary observations use the ledger's scaled integers.
The signal model is an interpretable heuristic, not a fitted or optimal policy.
Use a fresh strategy per session. No access to synthetic regime or future flow.
"""
from dataclasses import dataclass
from math import ceil, floor, sqrt, isfinite

from .domain import OrderIntent, Side, require_int
from .ledger import MONEY_SCALE
from .simulator import Observation


def clip(x: float, lo: float, hi: float) -> float:
    return min(hi, max(lo, x))


@dataclass(frozen=True, slots=True)
class StrategyConfig:
    position_limit: int = 50
    size: int = 5
    max_order_size: int = 10
    base_half_spread: float = 1.5
    inventory_skew: float = 12.0
    vol_weight: float = .9
    toxicity_weight: float = 4.0
    trend_weight: float = 2.0
    alpha: float = .12
    fee_buffer_ticks: float = 0.0

    def __post_init__(self):
        for name in ('position_limit', 'size', 'max_order_size'):
            require_int(name, getattr(self, name), 1)
        if self.size > self.max_order_size:
            raise ValueError('size exceeds max_order_size')
        for name in ('base_half_spread', 'inventory_skew', 'vol_weight', 'toxicity_weight',
                     'trend_weight', 'alpha', 'fee_buffer_ticks'):
            value = getattr(self, name)
            if type(value) not in (int, float) or not isfinite(value) or not 0 <= value <= 1000:
                raise ValueError(f'invalid {name}')
        if not 0 < self.alpha <= 1 or self.base_half_spread < 1:
            raise ValueError('invalid smoothing or spread')


@dataclass(frozen=True, slots=True)
class Signals:
    volatility: float
    trend: float
    flow_imbalance: float
    toxicity: float
    depth_imbalance: float


@dataclass(frozen=True, slots=True)
class Decision:
    step: int
    signals: Signals
    center_offset: float
    half_spread: float
    orders: tuple[OrderIntent, ...]
    reason: str


class SignalEngine:
    """Constant-memory EWMA of observed moves, flow and negative maker markouts."""
    def __init__(self, alpha: float):
        self.alpha = alpha
        self.last_step = -1
        self.last_ref = None
        self.variance = 2.25
        self.trend = self.flow = self.toxicity = 0.0

    def update(self, o: Observation) -> Signals:
        if o.step <= self.last_step:
            raise ValueError('stale or duplicate observation')
        require_int('reference_ticks', o.reference_ticks, 1)
        a = self.alpha
        if self.last_ref is not None:
            # Clip innovation to limit the persistence of extreme outliers.
            delta = clip(o.reference_ticks - self.last_ref, -100.0, 100.0)
            self.trend = (1-a)*self.trend + a*delta
            self.variance = (1-a)*self.variance + a*delta*delta
            signed = o.previous_signed_volume / max(1, o.previous_total_volume)
            self.flow = (1-a)*self.flow + a*clip(signed, -1, 1)
            # Aggregate markout is observed only after the prior step. This is
            # a loss proxy, not a probability of informed trading.
            loss = max(0, -o.previous_agent_markout_units) / MONEY_SCALE
            adverse = clip(loss / max(5, abs(o.previous_agent_signed_volume)*3), 0, 1)
            self.toxicity = (1-a)*self.toxicity + a*adverse
        self.last_step, self.last_ref = o.step, o.reference_ticks
        m = o.market
        imbalance = (m.bid_size-m.ask_size)/max(1,m.bid_size+m.ask_size)
        return Signals(sqrt(self.variance), self.trend, self.flow, self.toxicity, imbalance)


def _orders(o: Observation, cfg: StrategyConfig, center_offset: float, half: float,
            toxicity: float = 0.0, trend: float = 0.0) -> tuple[OrderIntent, ...]:
    m = o.market
    if m.best_bid is None or m.best_ask is None:
        return ()
    # Construct integer prices relative to the integer reference, never cast
    # the absolute price to float. Round outward and preserve passive limits.
    bid = min(o.reference_ticks + floor(center_offset-half), m.best_ask-1)
    ask = max(o.reference_ticks + ceil(center_offset+half), m.best_bid+1)
    if bid >= ask:
        return ()
    orders = []
    for side, price in ((Side.BUY,bid), (Side.SELL,ask)):
        exposure = side.sign*o.position/cfg.position_limit
        # Size down on the inventory-increasing side; reduce risk in toxic flow.
        scale = clip(1-.80*exposure-.60*toxicity-.10*max(0,-side.sign*trend), .15, 1.5)
        qty = min(cfg.max_order_size, cfg.position_limit-side.sign*o.position,
                  max(1, floor(cfg.size*scale)))
        if price > 0 and qty > 0:
            orders.append(OrderIntent(side,price,qty))
    return tuple(orders)


class InventoryAware:
    """Inventory-only baseline, with the same quantity and exposure constraints."""
    def __init__(self, config: StrategyConfig = StrategyConfig()):
        self.config = config

    def quote(self, observation: Observation) -> tuple[OrderIntent, ...]:
        c = self.config
        offset = -c.inventory_skew*clip(observation.position/c.position_limit,-1,1)
        return _orders(observation,c,offset,c.base_half_spread+c.fee_buffer_ticks)


class AdaptiveMarketMaker:
    """A-S-inspired inventory skew plus causal volatility and flow signals."""
    def __init__(self, config: StrategyConfig = StrategyConfig()):
        self.config = config
        self.signal_engine = SignalEngine(config.alpha)
        self.last_decision: Decision | None = None

    def quote(self, observation: Observation) -> tuple[OrderIntent, ...]:
        c, o = self.config, observation
        s = self.signal_engine.update(o)
        m = o.market
        if m.best_bid is None or m.best_ask is None:
            self.last_decision = Decision(o.step,s,0,0,(),'one_sided_market')
            return ()
        position_fraction = clip(o.position/c.position_limit,-1,1)
        # Linear inventory penalty with a volatility-dependent multiplier is
        # inspired by the A-S reservation price; not its closed-form optimum.
        skew = -position_fraction*c.inventory_skew*(1+min(s.volatility/8,1))
        forecast = clip(c.trend_weight*s.trend + .6*s.flow_imbalance + .5*s.depth_imbalance,-8,8)
        offset = skew+forecast
        half = (c.base_half_spread + c.vol_weight*max(0,s.volatility-1.5)
                + c.toxicity_weight*s.toxicity + c.fee_buffer_ticks)
        # A thin book warrants a larger uncertainty buffer.
        if min(m.bid_size,m.ask_size) < 5:
            half += 1
        orders = _orders(o,c,offset,half,s.toxicity,s.trend)
        self.last_decision = Decision(o.step,s,offset,half,orders,'adaptive_passive')
        return orders
