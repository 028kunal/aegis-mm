"""Single-writer, single-instrument OMS for normalized authoritative reports.

In-memory only. No socket, venue authentication, crash recovery or live-money
permission. The caller must serialize all events and supply a fresh account.
"""
from dataclasses import dataclass, replace
from enum import Enum
import re

from ..domain import MarketSnapshot, OrderIntent, Side, require_int
from ..ledger import MONEY_SCALE


class State(str, Enum):
    SENT = 'SENT'
    LIVE = 'LIVE'
    PARTIAL = 'PARTIAL'
    CANCEL_PENDING = 'CANCEL_PENDING'
    UNKNOWN = 'UNKNOWN'
    FILLED = 'FILLED'
    CANCELED = 'CANCELED'
    REJECTED = 'REJECTED'
    ABSENT = 'ABSENT'  # mock authority confirms no order ever arrived


TERMINAL = frozenset((State.FILLED, State.CANCELED, State.REJECTED, State.ABSENT))


class Kind(str, Enum):
    ACK = 'ACK'
    FILL = 'FILL'
    CANCELED = 'CANCELED'
    REJECTED = 'REJECTED'
    CANCEL_REJECTED = 'CANCEL_REJECTED'


@dataclass(frozen=True, slots=True)
class Limits:
    position: int = 50
    order_quantity: int = 10
    order_notional_units: int = 1_000_000 * MONEY_SCALE
    open_orders: int = 16
    price_distance_ticks: int = 100
    market_age_ns: int = 100_000_000
    maker_fee_ceiling_bps: int = 10
    max_loss_units: int = 20_000 * MONEY_SCALE
    max_drawdown_units: int = 20_000 * MONEY_SCALE
    max_session_orders: int = 100_000
    max_reports: int = 500_000

    def __post_init__(self):
        for key in self.__dataclass_fields__:
            require_int(key, getattr(self, key), 1)
        if self.maker_fee_ceiling_bps > MONEY_SCALE:
            raise ValueError('invalid fee ceiling')


@dataclass(frozen=True, slots=True)
class Order:
    client_id: str
    intent: OrderIntent
    state: State = State.SENT
    filled: int = 0
    venue_id: str | None = None
    cancel_requested: bool = False

    @property
    def remaining(self):
        return 0 if self.state in TERMINAL else self.intent.quantity - self.filled


@dataclass(frozen=True, slots=True)
class Report:
    event_id: str
    client_id: str
    venue_id: str
    kind: Kind
    cumulative: int
    quantity: int = 0
    price_ticks: int = 0
    fee_units: int = 0
    execution_id: str = ''

    def __post_init__(self):
        for key in ('event_id', 'client_id', 'venue_id'):
            val = getattr(self, key)
            if not isinstance(val, str) or not val.strip() or len(val) > 128:
                raise ValueError(f'invalid {key}')
        if not isinstance(self.kind, Kind):
            raise ValueError('invalid report kind')
        for key in ('cumulative', 'quantity', 'price_ticks', 'fee_units'):
            require_int(key, getattr(self, key))
        if self.kind is Kind.FILL:
            if not self.quantity or not self.price_ticks or not isinstance(self.execution_id, str) or not self.execution_id.strip() or len(self.execution_id)>128:
                raise ValueError('invalid execution')
        elif self.quantity or self.price_ticks or self.fee_units or self.execution_id:
            raise ValueError('non-fill report contains execution data')


class OMS:
    """Long-only funded account with integer units and latched fail-closed state.

    ACKs and fills are authoritative, not inferred from book data. A transport
    timeout is not a rejection. Unknown orders retain reservations; new risk
    remains blocked even when a later report arrives. Reopening requires a
    separately verified recovery process, intentionally not implemented here.
    """
    def __init__(self, session_id: str, cash_units: int, limits: Limits = Limits()):
        if not isinstance(session_id, str) or not re.fullmatch(r'[A-Za-z0-9_-]{1,40}', session_id):
            raise ValueError('invalid session ID')
        require_int('cash_units', cash_units, 1)
        if not isinstance(limits, Limits):
            raise ValueError('invalid limits')
        self.session_id, self.limits = session_id, limits
        self.initial_cash_units = self.cash_units = self.peak_equity_units = cash_units
        self.position = self.fees_units = 0
        self.halt_reason = None
        self._orders: dict[str, Order] = {}
        self._reports: dict[str, Report] = {}
        self._executions: dict[str, tuple] = {}
        self._venue_ids: dict[str, str] = {}
        self._market = None
        self._received = self._now = None

    @property
    def orders(self):
        return tuple(self._orders.values())

    def halt(self, reason):
        if self.halt_reason is None:
            self.halt_reason = reason

    def _fault(self, reason):
        self.halt(reason)
        raise ValueError(reason)

    def _clock(self, now):
        try:
            require_int('now_ns', now)
        except ValueError:
            self._fault('invalid_clock')
        if self._now is not None and now < self._now:
            self._fault('clock_reversal')
        self._now = now

    def market(self, snapshot: MarketSnapshot, received_ns: int, now_ns: int):
        self._clock(now_ns)
        if not isinstance(snapshot, MarketSnapshot) or type(received_ns) is not int or not 0 <= received_ns <= now_ns:
            self._fault('invalid_market')
        if self._market is not None and (snapshot.sequence != self._market.sequence + 1 or received_ns < self._received):
            self._fault('market_sequence_gap_or_reversal')
        self._market, self._received = snapshot, received_ns
        self.watchdog(now_ns)
        self._check_risk()

    def watchdog(self, now_ns):
        self._clock(now_ns)
        if self._received is None or now_ns - self._received > self.limits.market_age_ns:
            self.halt('stale_market')
        return self.halt_reason

    def reservations(self):
        buys = [o for o in self.orders if o.remaining and o.intent.side is Side.BUY]
        sells = [o for o in self.orders if o.remaining and o.intent.side is Side.SELL]
        reserved_cash = sum(o.remaining * o.intent.price_ticks * (MONEY_SCALE + self.limits.maker_fee_ceiling_bps) for o in buys)
        return reserved_cash, sum(o.remaining for o in buys), sum(o.remaining for o in sells)

    def _check_risk(self):
        cash, buy, sell = self.reservations()
        if cash > self.cash_units or sell > self.position or self.position + buy > self.limits.position:
            self.halt('funding_or_position_breach')
        m = self._market
        if m is not None and m.best_bid is not None and m.best_ask is not None:
            equity = self.cash_units + self.position * (m.best_bid + m.best_ask) * (MONEY_SCALE // 2)
            self.peak_equity_units = max(self.peak_equity_units, equity)
            if self.initial_cash_units - equity >= self.limits.max_loss_units:
                self.halt('loss_limit')
            if self.peak_equity_units - equity >= self.limits.max_drawdown_units:
                self.halt('drawdown_limit')

    def submit(self, intent: OrderIntent, now_ns: int) -> Order:
        """Reserve BEFORE transport; exactly one send attempt per returned ID."""
        self.watchdog(now_ns)
        self._check_risk()
        if self.halt_reason:
            raise ValueError('halted: ' + self.halt_reason)
        if not isinstance(intent, OrderIntent):
            raise ValueError('invalid intent')
        m, l = self._market, self.limits
        if m.best_bid is None or m.best_ask is None:
            raise ValueError('one_sided_market')
        p, q, side = intent.price_ticks, intent.quantity, intent.side
        active = tuple(o for o in self.orders if o.remaining)
        if len(self._orders) >= l.max_session_orders:
            self._fault('session_order_capacity')
        if len(active) >= l.open_orders or q > l.order_quantity or p*q*MONEY_SCALE > l.order_notional_units:
            raise ValueError('order_limit')
        if abs(2*p-m.best_bid-m.best_ask) > 2*l.price_distance_ticks:
            raise ValueError('price_collar')
        if (side is Side.BUY and p >= m.best_ask) or (side is Side.SELL and p <= m.best_bid):
            raise ValueError('not_passive')
        if any(o.intent.side is not side and (p-o.intent.price_ticks)*side.sign >= 0 for o in active):
            raise ValueError('self_cross')
        cash, buy, sell = self.reservations()
        if side is Side.BUY and (cash + p*q*(MONEY_SCALE+l.maker_fee_ceiling_bps)>self.cash_units or self.position+buy+q>l.position):
            raise ValueError('buy_reservation_limit')
        if side is Side.SELL and sell+q>self.position:
            raise ValueError('sell_reservation_limit')
        order = Order(f'{self.session_id}-{len(self._orders)+1}', intent)
        self._orders[order.client_id] = order
        return order

    def _get(self, client_id):
        if client_id not in self._orders:
            self._fault('unknown_client_order')
        return self._orders[client_id]

    def cancel(self, client_id):
        """Cancel is permitted during halt, but never implicitly retried."""
        o = self._get(client_id)
        if not o.remaining or o.cancel_requested:
            raise ValueError('cancel_not_available')
        new = replace(o, state=State.CANCEL_PENDING, cancel_requested=True)
        self._orders[client_id] = new
        return new

    def timeout(self, client_id):
        o = self._get(client_id)
        if o.remaining:
            self._orders[client_id] = replace(o, state=State.UNKNOWN)
            self.halt('ambiguous_order_outcome')

    def resolve_mock_absent(self, client_id, proof_ns, report_count):
        """Only the fenced, fully drained local mock recovery controller may call.

        The proof is an audit record, not a generic exchange nonexistence proof.
        No synthetic rejection or venue identity is invented.
        """
        self._clock(proof_ns)
        require_int('report_count', report_count)
        o = self._get(client_id)
        if (not self.halt_reason or o.state not in (State.SENT, State.UNKNOWN, State.CANCEL_PENDING)
                or o.filled or o.venue_id is not None):
            self._fault('invalid_mock_absence_resolution')
        self._orders[client_id] = replace(o, state=State.ABSENT)
        self._check_risk()

    def recover_mock_cancel(self, client_id, venue_id, cumulative, proof_ns, report_count):
        """Record one authorized cancellation against confirmed working mock order."""
        self._clock(proof_ns)
        require_int('report_count', report_count)
        require_int('cumulative', cumulative)
        o = self._get(client_id)
        if (not self.halt_reason or not o.remaining or not o.venue_id
                or o.venue_id != venue_id or o.filled != cumulative):
            self._fault('invalid_mock_cancel_resolution')
        new = replace(o, state=State.CANCEL_PENDING, cancel_requested=True)
        self._orders[client_id] = new
        return new

    def apply(self, report: Report) -> bool:
        """Returns False on exact replay; invalid/conflicting events latch halt.

        Fills before ACK and during cancel are accepted. A cancel ACK may not
        release reservations if its cumulative fill quantity is unreconciled.
        """
        if not isinstance(report, Report):
            self._fault('invalid_report')
        r = report
        prior = self._reports.get(r.event_id)
        if prior is not None:
            if prior != r:
                self._fault('conflicting_event_id')
            return False
        o = self._get(r.client_id)
        if o.state is State.ABSENT:
            self._fault('report_after_confirmed_mock_absence')
        if o.venue_id not in (None, r.venue_id) or self._venue_ids.get(r.venue_id, r.client_id) != r.client_id:
            self._fault('conflicting_venue_order_id')
        if r.kind is Kind.FILL:
            identity = (r.client_id, r.venue_id, r.cumulative, r.quantity, r.price_ticks, r.fee_units)
            if r.execution_id in self._executions:
                if self._executions[r.execution_id] != identity:
                    self._fault('conflicting_execution_id')
                self._reports[r.event_id] = r
                if len(self._reports) >= self.limits.max_reports:
                    self.halt('report_capacity')
                return False
            if o.state in TERMINAL or r.cumulative != o.filled+r.quantity or r.cumulative>o.intent.quantity:
                self._fault('unreconciled_fill_quantity')
            if (r.price_ticks-o.intent.price_ticks)*o.intent.side.sign>0:
                self._fault('execution_outside_limit')
            # Account the actual fee even if it exceeds the reservation assumption.
            self.cash_units -= o.intent.side.sign*r.price_ticks*r.quantity*MONEY_SCALE+r.fee_units
            self.position += o.intent.side.sign*r.quantity
            self.fees_units += r.fee_units
            state = State.FILLED if r.cumulative==o.intent.quantity else (State.CANCEL_PENDING if o.cancel_requested else State.PARTIAL)
            new = replace(o, state=state, filled=r.cumulative, venue_id=r.venue_id)
            self._executions[r.execution_id] = identity
            if r.fee_units > r.price_ticks*r.quantity*self.limits.maker_fee_ceiling_bps:
                self.halt('fee_ceiling_exceeded')
        else:
            if r.cumulative != o.filled:
                self._fault('unreconciled_cumulative_quantity')
            if r.kind is Kind.ACK:
                if o.state is State.REJECTED:
                    self._fault('ack_after_rejection')
                state = o.state if o.state in TERMINAL else (State.CANCEL_PENDING if o.cancel_requested else (State.PARTIAL if o.filled else State.LIVE))
                new = replace(o, state=state, venue_id=r.venue_id)
            elif r.kind is Kind.CANCELED:
                if o.state in (State.REJECTED, State.FILLED):
                    self._fault('inconsistent_cancel_terminal')
                new = replace(o, state=State.CANCELED, venue_id=r.venue_id)
            elif r.kind is Kind.REJECTED:
                if o.filled or o.state not in (State.SENT, State.UNKNOWN, State.REJECTED, State.CANCEL_PENDING) or o.venue_id is not None and o.state is not State.REJECTED:
                    self._fault('inconsistent_rejection')
                new = replace(o, state=State.REJECTED, venue_id=r.venue_id)
            else:
                if not o.cancel_requested or o.state in TERMINAL:
                    self._fault('unexpected_cancel_rejection')
                new = replace(o, state=State.UNKNOWN, venue_id=r.venue_id)
                self.halt('cancel_rejected_reconcile')
        self._orders[r.client_id] = new
        self._venue_ids[r.venue_id] = r.client_id
        self._reports[r.event_id] = r
        # Soft cap: stop new risk, but never discard authoritative fills.
        if len(self._reports) >= self.limits.max_reports:
            self.halt('report_capacity')
        self._check_risk()
        return True
