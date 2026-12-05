"""Normalized L2 depth, exact units. Sequence is assigned by the validated feed adapter.
Provider sequence ranges and snapshot grouping must be checked before normalization.
"""
from dataclasses import dataclass
from .domain import Side, MarketSnapshot, require_int

Level = tuple[int, int]

@dataclass(frozen=True, slots=True)
class Depth:
    timestamp_ns: int
    sequence: int
    bids: tuple[Level, ...]
    asks: tuple[Level, ...]

    def __post_init__(self):
        require_int('timestamp_ns', self.timestamp_ns)
        require_int('sequence', self.sequence)
        for levels, reverse in ((self.bids, True), (self.asks, False)):
            if not isinstance(levels, tuple):
                raise ValueError('levels must be immutable tuples')
            for level in levels:
                if not isinstance(level, tuple) or len(level) != 2:
                    raise ValueError('invalid level')
                require_int('price', level[0], 1)
                require_int('quantity', level[1], 1)
            prices = [p for p, _ in levels]
            if prices != sorted(set(prices), reverse=reverse):
                raise ValueError('unordered or duplicate prices')
        if self.bids and self.asks and self.bids[0][0] >= self.asks[0][0]:
            raise ValueError('crossed depth')

    @property
    def bbo(self):
        b = self.bids[0] if self.bids else (None, 0)
        a = self.asks[0] if self.asks else (None, 0)
        return MarketSnapshot(self.sequence, b[0], a[0], b[1], a[1])

    def queue_size(self, side: Side, price: int) -> int | None:
        """None means outside observed depth, not a zero queue."""
        if not isinstance(side, Side):
            raise ValueError('invalid side')
        require_int('price', price, 1)
        if not self.bids or not self.asks:
            return None
        levels = self.bids if side is Side.BUY else self.asks
        if (side is Side.BUY and price < levels[-1][0]) or (side is Side.SELL and price > levels[-1][0]):
            return None
        return dict(levels).get(price, 0)

class DepthBuilder:
    """Atomic grouped absolute updates. A broken sequence latches a fault."""
    def __init__(self):
        self.depth: Depth | None = None
        self.faulted = False

    def snapshot(self, depth: Depth) -> Depth:
        if self.faulted:
            raise ValueError('book faulted; create a new explicitly bounded segment')
        if not isinstance(depth, Depth) or self.depth is not None:
            raise ValueError('snapshot requires a fresh segment')
        self.depth = depth
        return depth

    def delta(self, timestamp_ns: int, sequence: int, changes: tuple[tuple[Side,int,int], ...]) -> Depth:
        try:
            if self.faulted or self.depth is None:
                raise ValueError('no valid snapshot')
            require_int('timestamp_ns', timestamp_ns)
            require_int('sequence', sequence)
            old = self.depth
            if sequence != old.sequence + 1 or timestamp_ns < old.timestamp_ns:
                raise ValueError('sequence gap, duplicate or time reversal')
            bids, asks = dict(old.bids), dict(old.asks)
            seen = set()
            for side, price, quantity in changes:
                if not isinstance(side, Side):
                    raise ValueError('invalid side')
                require_int('price', price, 1)
                require_int('quantity', quantity)
                if (side, price) in seen:
                    raise ValueError('duplicate update in group')
                seen.add((side, price))
                levels = bids if side is Side.BUY else asks
                if quantity:
                    levels[price] = quantity
                else:
                    levels.pop(price, None)
            new = Depth(timestamp_ns, sequence, tuple(sorted(bids.items(), reverse=True)), tuple(sorted(asks.items())))
        except (ValueError, TypeError):
            self.faulted = True
            raise
        self.depth = new
        return new
