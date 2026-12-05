"""Single-writer, deterministic price-time-priority limit order book.

All prices are positive integer ticks, quantities integer lots. The caller
serializes commands. IOC orders never rest; post-only orders never take.
Self-trade prevention cancels the unfilled incoming quantity.
"""
from dataclasses import dataclass, replace
import heapq

from .domain import MarketSnapshot, OrderIntent, Side, require_int


@dataclass(frozen=True, slots=True)
class RestingOrder:
    order_id: int
    owner: str
    side: Side
    price_ticks: int
    remaining: int


@dataclass(frozen=True, slots=True)
class Fill:
    fill_id: int
    maker_order_id: int
    taker_order_id: int
    maker: str
    taker: str
    taker_side: Side
    price_ticks: int
    quantity: int


@dataclass(frozen=True, slots=True)
class OrderResult:
    order_id: int
    fills: tuple[Fill, ...]
    resting: int
    cancelled: int
    reason: str


class OrderBook:
    def __init__(self) -> None:
        self._orders: dict[int, RestingOrder] = {}
        self._heaps: dict[Side, list[tuple[int, int]]] = {s: [] for s in Side}
        self._depth: dict[Side, dict[int, int]] = {s: {} for s in Side}
        self._next_order = 1
        self._next_fill = 1
        self._sequence = 0

    @staticmethod
    def _key(order: RestingOrder) -> tuple[int, int]:
        return (-order.side.sign * order.price_ticks, order.order_id)

    @staticmethod
    def _owner(owner: str) -> None:
        if not isinstance(owner, str) or not owner.strip():
            raise ValueError("owner must be a nonempty string")

    def _best(self, side: Side) -> RestingOrder | None:
        heap = self._heaps[side]
        while heap and heap[0][1] not in self._orders:
            heapq.heappop(heap)
        return self._orders[heap[0][1]] if heap else None

    def _change_depth(self, side: Side, price: int, delta: int) -> None:
        depth = self._depth[side]
        new = depth.get(price, 0) + delta
        if new < 0:
            raise RuntimeError("negative book depth")
        if new:
            depth[price] = new
        else:
            depth.pop(price, None)

    def _compact(self) -> None:
        # Amortized rebuild bounds memory under cancellation-heavy workloads.
        for side, heap in self._heaps.items():
            if len(heap) > 2 * len(self._orders) + 64:
                heap[:] = [self._key(o) for o in self._orders.values() if o.side is side]
                heapq.heapify(heap)

    def snapshot(self) -> MarketSnapshot:
        bid, ask = self._best(Side.BUY), self._best(Side.SELL)
        return MarketSnapshot(
            self._sequence,
            bid.price_ticks if bid else None,
            ask.price_ticks if ask else None,
            self._depth[Side.BUY][bid.price_ticks] if bid else 0,
            self._depth[Side.SELL][ask.price_ticks] if ask else 0,
        )

    def active_orders(self, owner: str | None = None) -> tuple[RestingOrder, ...]:
        return tuple(o for o in self._orders.values() if owner is None or o.owner == owner)

    def cancel(self, owner: str, order_id: int) -> bool:
        self._owner(owner)
        require_int("order_id", order_id, 1)
        order = self._orders.get(order_id)
        if order is None or order.owner != owner:
            return False
        del self._orders[order_id]
        self._change_depth(order.side, order.price_ticks, -order.remaining)
        self._sequence += 1
        self._compact()
        return True

    def submit(self, owner: str, intent: OrderIntent, *, post_only: bool = False,
               ioc: bool = False) -> OrderResult:
        self._owner(owner)
        if not isinstance(intent, OrderIntent):
            raise ValueError("intent must be an OrderIntent")
        if type(post_only) is not bool or type(ioc) is not bool or (post_only and ioc):
            raise ValueError("invalid time-in-force flags")
        order_id = self._next_order
        self._next_order += 1
        self._sequence += 1
        opposite = Side.SELL if intent.side is Side.BUY else Side.BUY
        remaining = intent.quantity
        fills: list[Fill] = []
        reason = "accepted"

        def crosses(order: RestingOrder) -> bool:
            return intent.side.sign * (intent.price_ticks - order.price_ticks) >= 0

        while remaining:
            maker = self._best(opposite)
            if maker is None or not crosses(maker):
                break
            if post_only:
                return OrderResult(order_id, (), 0, remaining, "post_only_would_cross")
            if maker.owner == owner:
                reason = "self_trade_prevented"
                break
            qty = min(remaining, maker.remaining)
            fills.append(Fill(self._next_fill, maker.order_id, order_id, maker.owner,
                              owner, intent.side, maker.price_ticks, qty))
            self._next_fill += 1
            remaining -= qty
            self._change_depth(maker.side, maker.price_ticks, -qty)
            if qty == maker.remaining:
                del self._orders[maker.order_id]
            else:
                self._orders[maker.order_id] = replace(maker, remaining=maker.remaining - qty)

        resting = cancelled = 0
        if remaining and (ioc or reason == "self_trade_prevented"):
            cancelled = remaining
            if reason == "accepted":
                reason = "ioc_remainder_cancelled"
        elif remaining:
            resting = remaining
            order = RestingOrder(order_id, owner, intent.side, intent.price_ticks, remaining)
            self._orders[order_id] = order
            heapq.heappush(self._heaps[order.side], self._key(order))
            self._change_depth(order.side, order.price_ticks, remaining)
        self._compact()
        return OrderResult(order_id, tuple(fills), resting, cancelled, reason)

    def verify_invariants(self) -> None:
        """Explicit expensive diagnostic; keep off the production hot path."""
        expected: dict[Side, dict[int, int]] = {s: {} for s in Side}
        for order_id, order in self._orders.items():
            if order_id != order.order_id or not 0 < order_id < self._next_order:
                raise AssertionError("invalid live order id")
            if order.remaining <= 0 or order.price_ticks <= 0:
                raise AssertionError("nonpositive live order")
            d = expected[order.side]
            d[order.price_ticks] = d.get(order.price_ticks, 0) + order.remaining
        if expected != self._depth:
            raise AssertionError("depth does not reconcile")
        for side, heap in self._heaps.items():
            live = [key for key in heap if key[1] in self._orders]
            keys = [self._key(o) for o in self._orders.values() if o.side is side]
            if sorted(live) != sorted(keys):
                raise AssertionError("heap/live order mismatch")
            if any(heap[(i - 1) // 2] > heap[i] for i in range(1, len(heap))):
                raise AssertionError("heap ordering violated")
        self.snapshot()  # validates positive depth and uncrossed market
