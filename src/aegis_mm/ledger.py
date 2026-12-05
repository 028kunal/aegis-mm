"""Exact, single-writer, double-entry execution accounting.

One tick-lot = 10,000 monetary units. Fees in integer basis points and
half-tick marks are exact. FIFO realized PnL excludes fees; net PnL includes
all fees. Negative cash/short positions are permitted by this ledger;
order admission and exposure constraints belong to the independent risk gate.
Fill IDs are scoped to one exchange session; replay in chronological order.
"""
from dataclasses import dataclass
from typing import Mapping

from .domain import MarketSnapshot, Side, require_int
from .order_book import Fill

MONEY_SCALE = 10_000


def midpoint_ticks_x2(snapshot: MarketSnapshot) -> int | None:
    """Exact twice-midpoint, or None when there is no two-sided market."""
    if snapshot.best_bid is None or snapshot.best_ask is None:
        return None
    return snapshot.best_bid + snapshot.best_ask


@dataclass(frozen=True, slots=True)
class FeeSchedule:
    maker_bps: int = 0
    taker_bps: int = 1

    def __post_init__(self) -> None:
        for name in ("maker_bps", "taker_bps"):
            value = getattr(self, name)
            require_int(name, value)
            if value > MONEY_SCALE:
                raise ValueError("fee cannot exceed notional")


@dataclass(frozen=True, slots=True)
class Lot:
    signed_quantity: int
    entry_ticks: int


@dataclass(frozen=True, slots=True)
class Account:
    initial_cash_units: int
    cash_units: int
    position: int = 0
    lots: tuple[Lot, ...] = ()
    realized_gross_units: int = 0
    fees_units: int = 0
    volume: int = 0

    def unrealized_units(self, mark_ticks_x2: int) -> int:
        require_int("mark_ticks_x2", mark_ticks_x2, 1)
        return sum(lot.signed_quantity * (mark_ticks_x2 - 2 * lot.entry_ticks)
                   * (MONEY_SCALE // 2) for lot in self.lots)

    def equity_units(self, mark_ticks_x2: int) -> int:
        require_int("mark_ticks_x2", mark_ticks_x2, 1)
        return self.cash_units + self.position * mark_ticks_x2 * (MONEY_SCALE // 2)

    def pnl_units(self, mark_ticks_x2: int) -> int:
        return self.equity_units(mark_ticks_x2) - self.initial_cash_units


def _apply(account: Account, side: Side, price: int, quantity: int, fee: int) -> Account:
    """Pure FIFO transition; no account mutations before both sides validate."""
    signed = side.sign * quantity
    remainder = quantity
    realized = account.realized_gross_units
    new_lots: list[Lot] = []
    for lot in account.lots:
        if remainder and lot.signed_quantity * signed < 0:
            closed = min(remainder, abs(lot.signed_quantity))
            direction = 1 if lot.signed_quantity > 0 else -1
            realized += direction * closed * (price - lot.entry_ticks) * MONEY_SCALE
            remainder -= closed
            left = lot.signed_quantity - direction * closed
            if left:
                new_lots.append(Lot(left, lot.entry_ticks))
        else:
            new_lots.append(lot)
    if remainder:
        new_quantity = side.sign * remainder
        if new_lots and new_lots[-1].entry_ticks == price and new_lots[-1].signed_quantity * new_quantity > 0:
            previous = new_lots.pop()
            new_quantity += previous.signed_quantity
        new_lots.append(Lot(new_quantity, price))
    return Account(account.initial_cash_units,
                   account.cash_units - signed * price * MONEY_SCALE - fee,
                   account.position + signed, tuple(new_lots), realized,
                   account.fees_units + fee, account.volume + quantity)


class ExecutionLedger:
    """Atomic logical transitions under the caller's single-writer contract.

    Exact duplicate events are idempotent; conflicting IDs and out-of-order
    events fail closed. Session-local history is retained for replay checking.
    This is in-memory accounting, not a durable transaction database.
    """
    def __init__(self, initial_cash_units: Mapping[str, int],
                 fees: FeeSchedule = FeeSchedule()) -> None:
        if not isinstance(fees, FeeSchedule) or not initial_cash_units:
            raise ValueError("valid fees and at least one account required")
        self._accounts: dict[str, Account] = {}
        for owner, cash in initial_cash_units.items():
            if not isinstance(owner, str) or not owner.strip():
                raise ValueError("invalid account owner")
            require_int("initial_cash_units", cash)
            self._accounts[owner] = Account(cash, cash)
        self._initial_cash = sum(a.initial_cash_units for a in self._accounts.values())
        self._fees = fees
        self._fee_pool = 0
        self._history: dict[int, Fill] = {}
        self._last_fill = 0

    @property
    def fee_pool_units(self) -> int:
        return self._fee_pool

    @property
    def fill_count(self) -> int:
        return len(self._history)

    def account(self, owner: str) -> Account:
        return self._accounts[owner]

    def record(self, fill: Fill) -> bool:
        """Apply both counterparties once. Return False for identical replay."""
        if not isinstance(fill, Fill):
            raise ValueError("expected Fill")
        for name in ("fill_id", "maker_order_id", "taker_order_id", "price_ticks", "quantity"):
            require_int(name, getattr(fill, name), 1)
        if not isinstance(fill.taker_side, Side):
            raise ValueError("invalid taker side")
        if not all(isinstance(o, str) and o in self._accounts for o in (fill.maker, fill.taker)):
            raise ValueError("unknown counterparty")
        if fill.maker == fill.taker or fill.maker_order_id == fill.taker_order_id:
            raise ValueError("self trade or identical order IDs")
        if fill.fill_id in self._history:
            if self._history[fill.fill_id] != fill:
                raise ValueError("conflicting fill ID")
            return False
        if fill.fill_id <= self._last_fill:
            raise ValueError("out-of-order fill")
        notional = fill.price_ticks * fill.quantity
        maker_fee = notional * self._fees.maker_bps
        taker_fee = notional * self._fees.taker_bps
        maker_side = Side.SELL if fill.taker_side is Side.BUY else Side.BUY
        maker = _apply(self._accounts[fill.maker], maker_side, fill.price_ticks, fill.quantity, maker_fee)
        taker = _apply(self._accounts[fill.taker], fill.taker_side, fill.price_ticks, fill.quantity, taker_fee)
        self._accounts[fill.maker] = maker
        self._accounts[fill.taker] = taker
        self._fee_pool += maker_fee + taker_fee
        self._history[fill.fill_id] = fill
        self._last_fill = fill.fill_id
        return True

    def verify_invariants(self, mark_ticks_x2: int) -> None:
        require_int("mark_ticks_x2", mark_ticks_x2, 1)
        accounts = tuple(self._accounts.values())
        if sum(a.position for a in accounts) != 0:
            raise AssertionError("inventory conservation violated")
        if sum(a.cash_units for a in accounts) + self._fee_pool != self._initial_cash:
            raise AssertionError("cash conservation violated")
        if sum(a.fees_units for a in accounts) != self._fee_pool:
            raise AssertionError("fee reconciliation violated")
        for a in accounts:
            if sum(lot.signed_quantity for lot in a.lots) != a.position:
                raise AssertionError("lot inventory mismatch")
            if any(lot.signed_quantity * a.position <= 0 or lot.entry_ticks <= 0 for lot in a.lots):
                raise AssertionError("invalid FIFO lot")
            if a.pnl_units(mark_ticks_x2) != a.realized_gross_units + a.unrealized_units(mark_ticks_x2) - a.fees_units:
                raise AssertionError("PnL reconciliation violated")
        if sum(a.equity_units(mark_ticks_x2) for a in accounts) + self._fee_pool != self._initial_cash:
            raise AssertionError("equity conservation violated")


@dataclass(slots=True)
class DrawdownTracker:
    """Mark-to-market peak and maximum absolute drawdown, in monetary units."""
    peak_units: int
    max_drawdown_units: int = 0

    def __post_init__(self) -> None:
        if type(self.peak_units) is not int:
            raise ValueError("peak must be an integer")
        require_int("max_drawdown_units", self.max_drawdown_units)

    def update(self, equity_units: int) -> int:
        if type(equity_units) is not int:
            raise ValueError("equity must be an integer")
        self.peak_units = max(self.peak_units, equity_units)
        drawdown = self.peak_units - equity_units
        self.max_drawdown_units = max(self.max_drawdown_units, drawdown)
        return drawdown
