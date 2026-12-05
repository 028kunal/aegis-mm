"""LOBSTER L1 event replay. Counterfactual strict-through fills, not exchange reconstruction."""
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from itertools import zip_longest, islice
import csv
from typing import Iterable, TextIO

from .domain import MarketSnapshot, Side, require_int
from .ledger import ExecutionLedger, FeeSchedule, DrawdownTracker, MONEY_SCALE
from .order_book import Fill, RestingOrder
from .risk import RiskGate, RiskPolicy
from .simulator import Observation, Strategy

RAW_PER_TICK = 100  # 1 cent, LOBSTER prices are 1/10000 USD

@dataclass(frozen=True, slots=True)
class Event:
    timestamp_ns: int
    kind: int
    order_id: int
    size: int
    price_raw: int
    direction: int
    market: MarketSnapshot  # post-event, not available before the event


def read_events(messages: TextIO, books: TextIO, limit: int | None = None) -> Iterable[Event]:
    if limit is not None:
        require_int('limit', limit, 2)
    pairs = zip_longest(csv.reader(messages), csv.reader(books))
    last = -1
    for i, (m, b) in enumerate(islice(pairs, limit)):
        try:
            if m is None or b is None or len(m) != 6 or len(b) != 4:
                raise ValueError('expected aligned six-column messages and four-column L1 book')
            ns = Decimal(m[0]) * 1_000_000_000
            if not ns.is_finite() or ns != ns.to_integral_value() or not 0 <= ns < 86400*10**9:
                raise ValueError('invalid timestamp')
            ts = int(ns)
            if ts < last:
                raise ValueError('out-of-order timestamp')
            last = ts
            kind, oid, size, price, direction = map(int, m[1:])
            if kind not in range(1,8) or oid < 0 or size < 0 or direction not in (-1,1):
                raise ValueError('invalid event')
            if kind in (1,2,3,4,5) and (price <= 0 or size <= 0):
                raise ValueError('invalid order event')
            if kind == 7 and price not in (-1,0,1):
                raise ValueError('invalid halt status')
            ap, aq, bp, bq = map(int,b)
            if min(aq,bq) < 0 or (aq and ap <= 0) or (bq and bp <= 0):
                raise ValueError('invalid depth')
            # Round displayed prices outward to cents, never cross true BBO.
            bid = bp//RAW_PER_TICK if bq else None
            ask = (ap+RAW_PER_TICK-1)//RAW_PER_TICK if aq else None
            # Locked/crossed/invalid books suspend quoting rather than repair the data.
            if (bid is not None and bid <= 0) or (aq and bq and bp >= ap):
                bid = ask = None
                aq = bq = 0
            market = MarketSnapshot(i,bid,ask,bq,aq)
            yield Event(ts,kind,oid,size,price,direction,market)
        except (ValueError, InvalidOperation, OverflowError) as exc:
            raise ValueError(f'LOBSTER row {i+1}: {exc}') from exc


@dataclass(frozen=True, slots=True)
class ReplayConfig:
    position_limit: int = 50
    max_order_size: int = 10
    initial_cash_units: int = 10_000_000*MONEY_SCALE
    latency_ns: int = 1_000_000
    fees: FeeSchedule = FeeSchedule(1,1)
    risk: RiskPolicy = RiskPolicy(max_position_notional_units=5_000_000*MONEY_SCALE,
                                  max_resting_side_notional_units=5_000_000*MONEY_SCALE)

    def __post_init__(self):
        for name in ('position_limit','max_order_size','initial_cash_units'):
            require_int(name,getattr(self,name),1)
        require_int('latency_ns',self.latency_ns)
        if not isinstance(self.fees,FeeSchedule) or not isinstance(self.risk,RiskPolicy):
            raise ValueError('invalid fee or risk settings')


@dataclass(frozen=True, slots=True)
class ReplayResult:
    rows: int
    visible_trades: int
    fills: int
    volume: int
    pnl_units: int
    max_drawdown_units: int
    final_position: int
    max_abs_position: int
    fees_units: int
    rejected: int
    halt_reason: str | None
    start_ns: int
    end_ns: int


def replay(events: Iterable[Event], strategy: Strategy, config: ReplayConfig = ReplayConfig()) -> ReplayResult:
    c = config
    ledger = ExecutionLedger({'candidate':c.initial_cash_units,'historical_counterparty':c.initial_cash_units},c.fees)
    gate = RiskGate(c.risk,c.position_limit,c.max_order_size,c.initial_cash_units)
    dd = DrawdownTracker(c.initial_cash_units)
    live: list[RestingOrder] = []
    prev = None
    next_id = 1
    ref = 1
    prev_signed = prev_total = 0
    rows = visible = volume = rejected = maxpos = 0
    trading = True
    start = 0
    mark_x2 = 2
    for e in events:
        if e.market.sequence != rows or (prev is not None and e.timestamp_ns < prev.timestamp_ns):
            raise ValueError('non-contiguous or unordered replay')
        if prev is None:
            start = e.timestamp_ns
        if e.kind == 7:
            trading = e.price_raw == 1
            live.clear()
        # A previous quote may fill only if active strictly before this event
        # and the observed visible trade strictly traversed its price.
        signed_agent = markout = 0
        current_signed = current_total = 0
        trades = []
        if e.kind == 4:
            visible += 1
            current_signed, current_total = -e.direction*e.size,e.size
            if trading and prev is not None and e.timestamp_ns > prev.timestamp_ns and e.timestamp_ns-prev.timestamp_ns >= c.latency_ns:
                maker_side = Side.BUY if e.direction == 1 else Side.SELL
                left = e.size
                for o in sorted(live,key=lambda x:(-x.side.sign*x.price_ticks,x.order_id)):
                    if not left: break
                    if o.side is not maker_side or maker_side.sign*(o.price_ticks*RAW_PER_TICK-e.price_raw) <= 0:
                        continue
                    qty = min(left,o.remaining)
                    fill = Fill(ledger.fill_count+1,o.order_id,next_id,'candidate','historical_counterparty',
                                Side.SELL if maker_side is Side.BUY else Side.BUY,o.price_ticks,qty)
                    next_id += 1
                    ledger.record(fill)
                    left -= qty
                    volume += qty
                    signed_agent += maker_side.sign*qty
                    trades.append((maker_side.sign*qty,o.price_ticks))
                    # Enforce risk between fills, at the last observable mark.
                    a = ledger.account('candidate')
                    gate.mark(a.position,ref,a.equity_units(mark_x2))
                    if gate.halt_reason: break
        # Quotes expire on every event (synchronous cancellation assumption).
        live.clear()
        m = e.market
        if m.best_bid is not None and m.best_ask is not None:
            mark_x2 = m.best_bid+m.best_ask
            ref = max(1,mark_x2//2)
        a = ledger.account('candidate')
        eq = a.equity_units(mark_x2)
        dd.update(eq)
        maxpos = max(maxpos,abs(a.position))
        markout = sum(s*(mark_x2-2*p)*(MONEY_SCALE//2) for s,p in trades)
        # Previous-event information is now observable; current event is over.
        obs = Observation(rows,m,ref,a.position,a.cash_units,eq,current_signed,current_total,signed_agent,markout)
        ready = gate.begin(rows,m,ref,a.position,eq)
        if trading and ready:
            proposals = strategy.quote(obs)
            if not isinstance(proposals,tuple): raise ValueError('expected tuple of orders')
            for i,o in enumerate(proposals):
                from .domain import OrderIntent
                if not isinstance(o,OrderIntent): raise ValueError('invalid order proposal')
                if i >= c.risk.max_proposals:
                    rejected += len(proposals)-i; break
                # Use effective BBO including previously approved candidate quotes.
                bid,ask,bq,aq = m.best_bid,m.best_ask,m.bid_size,m.ask_size
                for rest in live:
                    if rest.side is Side.BUY and rest.price_ticks >= bid:
                        bq = rest.remaining if rest.price_ticks > bid else bq+rest.remaining; bid=rest.price_ticks
                    if rest.side is Side.SELL and rest.price_ticks <= ask:
                        aq = rest.remaining if rest.price_ticks < ask else aq+rest.remaining; ask=rest.price_ticks
                effective = MarketSnapshot(rows,bid,ask,bq,aq)
                reason = gate.reject_reason(rows,o,effective,a.position,tuple(live))
                if reason:
                    rejected += 1
                    if gate.halt_reason: live.clear()
                    continue
                live.append(RestingOrder(next_id,'candidate',o.side,o.price_ticks,o.quantity)); next_id += 1
                gate.verify_exposure(a.position,tuple(live))
        gate.verify_exposure(a.position,tuple(live))
        if rows % 1000 == 0: ledger.verify_invariants(mark_x2)
        prev = e
        rows += 1
    if rows < 2: raise ValueError('at least two aligned events required')
    ledger.verify_invariants(mark_x2)
    a = ledger.account('candidate')
    return ReplayResult(rows,visible,ledger.fill_count,volume,a.pnl_units(mark_x2),dd.max_drawdown_units,
                        a.position,maxpos,a.fees_units,rejected,gate.halt_reason,start,prev.timestamp_ns)
