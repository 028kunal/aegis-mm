"""Reproducible synthetic market inputs; private future information stays in the tape.

The reference price is an exogenous observable index, not an endogenous
price-impact model. Informed flow anticipates the next reference move.
"""
from dataclasses import dataclass
from enum import Enum
from random import Random
from typing import Iterator

from .domain import Side, require_int


class Regime(str, Enum):
    NORMAL = "normal"
    TREND_UP = "trend_up"
    TREND_DOWN = "trend_down"
    VOLATILE = "volatile"
    DROUGHT = "drought"
    TOXIC = "toxic"
    COMPETITIVE = "competitive"
    MIXED = "mixed"


@dataclass(frozen=True, slots=True)
class TapeConfig:
    steps: int = 1000
    seed: int = 42
    regime: Regime = Regime.MIXED
    initial_reference: int = 10_000
    regime_length: int = 100

    def __post_init__(self) -> None:
        require_int("steps", self.steps, 1)
        require_int("seed", self.seed)
        require_int("initial_reference", self.initial_reference, 100)
        require_int("regime_length", self.regime_length, 1)
        if not isinstance(self.regime, Regime):
            raise ValueError("invalid regime")


@dataclass(frozen=True, slots=True)
class Flow:
    side: Side
    quantity: int
    limit_ticks: int
    informed: bool


@dataclass(frozen=True, slots=True)
class MarketFrame:
    step: int
    reference_ticks: int
    next_reference_ticks: int
    half_spread: int
    bid_depth: int
    ask_depth: int
    competitor_depth: int
    competitor_improvement: int
    flow: tuple[Flow, ...]
    regime: Regime


# drift, standard deviation, half spread, depth, informed probability,
# mean flow size, probability of competitor improving the public quotes
_PROFILES = {
    Regime.NORMAL: (0.0, 1.5, 4, 18, .10, 9, .25),
    Regime.TREND_UP: (1.6, 2.0, 5, 16, .25, 11, .25),
    Regime.TREND_DOWN: (-1.6, 2.0, 5, 16, .25, 11, .25),
    Regime.VOLATILE: (0.0, 7.0, 8, 12, .35, 13, .25),
    Regime.DROUGHT: (0.0, 3.0, 12, 3, .25, 8, .10),
    Regime.TOXIC: (0.0, 7.0, 5, 10, .80, 15, .20),
    Regime.COMPETITIVE: (0.0, 2.0, 4, 18, .15, 12, .95),
}


def generate_tape(config: TapeConfig) -> Iterator[MarketFrame]:
    """Random draws depend only on config, never on agent actions or results."""
    rng = Random(config.seed)
    ref = config.initial_reference
    regimes = tuple(_PROFILES)
    active = config.regime
    for step in range(config.steps):
        if config.regime is Regime.MIXED and step % config.regime_length == 0:
            active = rng.choice(regimes)
        drift, sigma, half, depth, toxic_prob, size, compete = _PROFILES[active]
        move = round(rng.gauss(drift, sigma))
        if active is Regime.VOLATILE and rng.random() < .035:
            move += rng.choice((-1, 1)) * rng.randint(15, 45)
        next_ref = max(50, ref + move)
        half = max(2, half + rng.randint(-1, 1))
        bid_depth = max(1, depth + rng.randint(-depth // 2, depth // 2))
        ask_depth = max(1, depth + rng.randint(-depth // 2, depth // 2))
        competitor_depth = max(1, depth // 3 + rng.randint(0, 3))
        improvement = rng.randint(1, half - 1) if rng.random() < compete else 0
        events = []
        for _ in range(rng.randrange(1, 4)):
            informed = next_ref != ref and rng.random() < toxic_prob
            if informed:
                side = Side.BUY if next_ref > ref else Side.SELL
                limit = next_ref - side.sign  # informed traders require positive edge
            else:
                side = Side.BUY if rng.random() < .5 else Side.SELL
                limit = ref + side.sign * (half + rng.randint(0, 6))
            qty = max(1, int(rng.expovariate(1.0 / size)) + 1)
            events.append(Flow(side, min(qty, 5 * size), max(1, limit), informed))
        yield MarketFrame(step, ref, next_ref, half, bid_depth, ask_depth,
                          competitor_depth, improvement, tuple(events), active)
        ref = next_ref
