"""Validated domain contracts for the trading engine."""

from dataclasses import dataclass
from enum import Enum


def require_int(name: str, value: int, minimum: int = 0) -> None:
    """Reject invalid integers, including booleans."""
    if type(value) is not int or value < minimum:
        raise ValueError(f"{name} must be an integer >= {minimum}")


class Side(str, Enum):
    BUY = "BUY"
    SELL = "SELL"

    @property
    def sign(self) -> int:
        return 1 if self is Side.BUY else -1


@dataclass(frozen=True, slots=True)
class OrderIntent:
    """Validated limit order request using integer price ticks."""

    side: Side
    price_ticks: int
    quantity: int

    def __post_init__(self) -> None:
        if not isinstance(self.side, Side):
            raise ValueError("Invalid order side")
        require_int("price_ticks", self.price_ticks, 1)
        require_int("quantity", self.quantity, 1)


@dataclass(frozen=True, slots=True)
class MarketSnapshot:
    """Immutable market information visible to a trading strategy."""

    sequence: int
    best_bid: int | None
    best_ask: int | None
    bid_size: int
    ask_size: int

    def __post_init__(self) -> None:
        require_int("sequence", self.sequence)
        require_int("bid_size", self.bid_size)
        require_int("ask_size", self.ask_size)

        for name, price, size in (
            ("best_bid", self.best_bid, self.bid_size),
            ("best_ask", self.best_ask, self.ask_size),
        ):
            if price is None:
                if size != 0:
                    raise ValueError(f"{name}: absent price requires zero size")
            else:
                require_int(name, price, 1)
                require_int(f"{name}_size", size, 1)

        if self.best_bid is not None and self.best_ask is not None:
            if self.best_bid >= self.best_ask:
                raise ValueError("Locked or crossed market")

    @property
    def mid_ticks(self) -> float | None:
        if self.best_bid is None or self.best_ask is None:
            return None
        return (self.best_bid + self.best_ask) / 2

    @property
    def spread_ticks(self) -> int | None:
        if self.best_bid is None or self.best_ask is None:
            return None
        return self.best_ask - self.best_bid
