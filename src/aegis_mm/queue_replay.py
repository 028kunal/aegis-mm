"""Conservative queue execution primitives, not a complete venue simulator.
Only exact-price contra trades consume queue. No cancellation credit or inferred
sweep fills. Activation is at first eligible depth observation; equal-time trades
cannot fill newly activated orders. Cancel acknowledgments take effect strictly
before a later event; a trade at the cancellation deadline may still fill.
Ambiguous marketable quotes are quarantined and counted, never fabricated as fills.
"""
from dataclasses import dataclass
from .domain import Side, OrderIntent, require_int
from .l2 import Depth
from .ledger import Account, MONEY_SCALE

@dataclass(frozen=True, slots=True)
class TapeTrade:
    timestamp_ns: int
    trade_id: int
    aggressor: Side
    price: int
    quantity: int
    def __post_init__(self):
        for name, minimum in [('timestamp_ns',0),('trade_id',0),('price',1),('quantity',1)]:
            require_int(name, getattr(self,name), minimum)
        if not isinstance(self.aggressor, Side):
            raise ValueError('invalid aggressor')

@dataclass(slots=True)
class QueuedOrder:
    intent: OrderIntent
    activate_at: int
    remaining: int
    ahead: int | None = None
    activated_at: int | None = None
    cancel_at: int | None = None
    ambiguous: bool = False

class QueueVenue:
    """One quote per side, single writer; reserves pending and cancel-pending lots.
    Position-only guard here; full independent RiskGate and spot funding checks
    belong to the subsequent integrated replay. No network or actual orders.
    """
    def __init__(self, position_limit: int, order_limit: int, entry_ns: int, cancel_ns: int):
        for name, val, low in [('position_limit',position_limit,1),('order_limit',order_limit,1),('entry_ns',entry_ns,0),('cancel_ns',cancel_ns,0)]:
            require_int(name,val,low)
        self.position_limit, self.order_limit = position_limit, order_limit
        self.entry_ns, self.cancel_ns = entry_ns, cancel_ns
        self.position = 0
        self.orders: dict[Side, QueuedOrder] = {}
        self.book: Depth | None = None
        self.now = -1
        self.last_trade_id = -1
        self.ambiguous = 0
        self.rejected_activation = 0

    def _advance(self, now: int):
        require_int('timestamp', now)
        if now < self.now:
            raise ValueError('time reversal')
        self.now = now
        for side, order in tuple(self.orders.items()):
            if order.cancel_at is not None and now > order.cancel_at:
                del self.orders[side]

    def advance_time(self, now: int):
        """Apply scheduled cancellation acknowledgments without inventing a feed event."""
        self._advance(now)
        self.verify()

    @staticmethod
    def _passive(intent, depth):
        return bool(depth.bids and depth.asks and
                    (intent.price_ticks < depth.asks[0][0] if intent.side is Side.BUY else intent.price_ticks > depth.bids[0][0]))

    def observe(self, depth: Depth):
        if not isinstance(depth, Depth):
            raise ValueError('expected depth')
        if self.book is not None and depth.sequence != self.book.sequence + 1:
            raise ValueError('depth sequence gap')
        self._advance(depth.timestamp_ns)
        self.book = depth
        for side, order in tuple(self.orders.items()):
            if order.activated_at is None and self.now >= order.activate_at:
                # Do not activate at or after a known cancellation deadline.
                if order.cancel_at is not None and self.now >= order.cancel_at:
                    continue
                ahead = depth.queue_size(side, order.intent.price_ticks)
                if ahead is None or not self._passive(order.intent, depth):
                    self.rejected_activation += 1
                    del self.orders[side]
                    continue
                order.ahead, order.activated_at = ahead, self.now
            elif order.activated_at is not None and not self._passive(order.intent, depth) and not order.ambiguous:
                order.ambiguous = True
                self.ambiguous += 1
                self.cancel(side)
        self.verify()

    def submit(self, intent: OrderIntent) -> bool:
        if not isinstance(intent, OrderIntent):
            raise ValueError('expected intent')
        if self.book is None or self.now != self.book.timestamp_ns or intent.side in self.orders:
            return False
        if intent.quantity > self.order_limit or abs(self.position + intent.side.sign * intent.quantity) > self.position_limit:
            return False
        if not self._passive(intent,self.book) or self.book.queue_size(intent.side,intent.price_ticks) is None:
            return False
        self.orders[intent.side] = QueuedOrder(intent, self.now + self.entry_ns, intent.quantity)
        self.verify()
        return True

    def cancel(self, side: Side) -> bool:
        if not isinstance(side, Side):
            raise ValueError('invalid side')
        order = self.orders.get(side)
        if order is None or order.cancel_at is not None:
            return False
        order.cancel_at = self.now + self.cancel_ns
        return True

    def trade(self, trade: TapeTrade) -> int:
        if not isinstance(trade, TapeTrade) or trade.trade_id <= self.last_trade_id:
            raise ValueError('duplicate or out-of-order normalized trade ID')
        self._advance(trade.timestamp_ns)
        self.last_trade_id = trade.trade_id
        side = Side.SELL if trade.aggressor is Side.BUY else Side.BUY
        order = self.orders.get(side)
        if (order is None or order.activated_at is None or trade.timestamp_ns <= order.activated_at
                or order.ambiguous or order.intent.price_ticks != trade.price):
            return 0
        consumed = min(trade.quantity, order.ahead)
        order.ahead -= consumed
        fill = min(trade.quantity - consumed, order.remaining)
        order.remaining -= fill
        self.position += side.sign * fill
        if order.remaining == 0:
            del self.orders[side]
        self.verify()
        return fill

    def verify(self):
        for side, order in self.orders.items():
            if order.remaining <= 0 or (order.ahead is not None and order.ahead < 0):
                raise AssertionError('queue invariant')
            if abs(self.position + side.sign*order.remaining) > self.position_limit:
                raise AssertionError('reserved position invariant')
        if abs(self.position) > self.position_limit:
            raise AssertionError('position invariant')

@dataclass(frozen=True, slots=True)
class Liquidation:
    marked_units: int
    liquidated_units: int | None
    remaining_position: int
    taker_fee_units: int
    levels_used: int

def terminal_liquidation(account: Account, depth: Depth, taker_bps: int) -> Liquidation:
    """Non-mutating terminal estimate in exact tick-lot ledger units."""
    require_int('taker_bps', taker_bps)
    if taker_bps > MONEY_SCALE or not depth.bids or not depth.asks:
        raise ValueError('invalid fee or terminal depth')
    marked = account.pnl_units(depth.bids[0][0]+depth.asks[0][0])
    position = account.position
    cash, fees, used = account.cash_units, 0, 0
    for price, qty in (depth.bids if position > 0 else depth.asks):
        if not position:
            break
        signed = min(abs(position), qty) * (1 if position > 0 else -1)
        fee = abs(signed)*price*taker_bps
        cash += signed*price*MONEY_SCALE-fee
        fees += fee
        used += 1
        position -= signed
    return Liquidation(marked, None if position else cash-account.initial_cash_units, position, fees, used)
