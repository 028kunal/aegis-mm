"""Deterministic local mock transport; no sockets, credentials, or real orders.

Reports are an ordered, retained stream. Explicit injected fills exercise the
protocol, not a liquidity or matching model. Disconnect never implies cancel.
"""
from dataclasses import dataclass, replace
from enum import Enum
from heapq import heappop, heappush

from ..domain import OrderIntent, Side, require_int
from ..ledger import MONEY_SCALE
from .oms import Kind, OMS, Order, Report, State


class Outcome(str, Enum):
    NORMAL = 'normal'
    LOST_BEFORE = 'lost_before'
    LOST_AFTER = 'lost_after'


@dataclass(frozen=True, slots=True)
class VenueOrder:
    client_id: str
    venue_id: str
    intent: OrderIntent
    filled: int = 0
    state: State = State.LIVE

    @property
    def remaining(self):
        return self.intent.quantity - self.filled if self.state in (State.LIVE, State.PARTIAL) else 0


class MockVenue:
    def __init__(self, cash_units, fee_bps=1):
        require_int('cash_units', cash_units, 1)
        require_int('fee_bps', fee_bps)
        if fee_bps > MONEY_SCALE:
            raise ValueError('fee out of range')
        self.cash_units, self.fee_bps = cash_units, fee_bps
        self.position = self.fees_units = 0
        self.market = None
        self._orders = {}
        self._reports = []
        self._executions = 0

    @property
    def orders(self):
        return tuple(self._orders.values())

    @property
    def reports(self):
        return tuple(self._reports)

    def _emit(self, now, o, kind, **kw):
        r = Report(f'event-{len(self._reports)+1}', o.client_id, o.venue_id, kind, o.filled, **kw)
        self._reports.append((now, r))
        return r

    def submit(self, now, order):
        if order.client_id in self._orders:
            raise ValueError('duplicate venue submission')
        o = VenueOrder(order.client_id, f'venue-{len(self._orders)+1}', order.intent)
        p, q, s = o.intent.price_ticks, o.intent.quantity, o.intent.side
        m = self.market
        buys = sum(x.remaining*x.intent.price_ticks*(MONEY_SCALE+self.fee_bps) for x in self.orders if x.intent.side is Side.BUY)
        sells = sum(x.remaining for x in self.orders if x.intent.side is Side.SELL)
        crossing = any(x.remaining and x.intent.side is not s and (p-x.intent.price_ticks)*s.sign>=0 for x in self.orders)
        rejected = (m is None or m.best_bid is None or m.best_ask is None or crossing or
                    (s is Side.BUY and (p >= m.best_ask or buys+p*q*(MONEY_SCALE+self.fee_bps)>self.cash_units)) or
                    (s is Side.SELL and (p <= m.best_bid or sells+q>self.position)))
        if rejected:
            o = replace(o, state=State.REJECTED)
        self._orders[o.client_id] = o
        self._emit(now, o, Kind.REJECTED if rejected else Kind.ACK)

    def cancel(self, now, client_id):
        o = self._orders.get(client_id)
        # No fabricated authoritative report for an order never seen by venue.
        if o is None or not o.remaining:
            return
        o = replace(o, state=State.CANCELED)
        self._orders[client_id] = o
        self._emit(now, o, Kind.CANCELED)

    def fill(self, now, client_id, quantity, price_ticks=None):
        o = self._orders[client_id]
        require_int('quantity', quantity, 1)
        p = o.intent.price_ticks if price_ticks is None else price_ticks
        require_int('price_ticks', p, 1)
        if quantity > o.remaining or (p-o.intent.price_ticks)*o.intent.side.sign>0:
            raise ValueError('invalid mock fill')
        fee = p*quantity*self.fee_bps
        cash = self.cash_units-o.intent.side.sign*p*quantity*MONEY_SCALE-fee
        position = self.position+o.intent.side.sign*quantity
        if cash<0 or position<0:
            raise ValueError('mock funding breach')
        self.cash_units, self.position = cash, position
        self.fees_units += fee
        cumulative = o.filled+quantity
        o = replace(o, filled=cumulative, state=State.FILLED if cumulative==o.intent.quantity else State.PARTIAL)
        self._orders[client_id] = o
        self._executions += 1
        return self._emit(now, o, Kind.FILL, quantity=quantity, price_ticks=p, fee_units=fee, execution_id=f'exec-{self._executions}')


class MockLink:
    """One ordered command channel and one replayable report channel.

    Delays are virtual nanoseconds. LOST_AFTER queues the command but loses
    its transport receipt. LOST_BEFORE does not enqueue; client cannot know.
    """
    def __init__(self, venue, command_ns=10, report_ns=10):
        require_int('command_ns', command_ns)
        require_int('report_ns', report_ns)
        self.venue = venue
        self.command_ns, self.report_ns = command_ns, report_ns
        self.now = 0
        self.connected = True
        self._pending = []
        self._counter = self.cursor = 0

    def advance(self, now):
        require_int('now', now)
        if now < self.now:
            raise ValueError('mock clock reversal')
        while self._pending and self._pending[0][0]<=now:
            due, _, method, payload = heappop(self._pending)
            getattr(self.venue, method)(due, payload)
        self.now = now

    def send(self, method, payload, outcome):
        if method not in ('submit','cancel') or not isinstance(outcome, Outcome):
            raise ValueError('invalid mock command')
        if not self.connected or outcome is Outcome.LOST_BEFORE:
            return False
        self._counter += 1
        heappush(self._pending,(self.now+self.command_ns,self._counter,method,payload))
        return outcome is Outcome.NORMAL

    def poll(self, oms, cutoff=None):
        if not self.connected:
            return 0
        count = 0
        cutoff = self.now if cutoff is None else min(cutoff,self.now)
        reports = self.venue.reports
        while self.cursor<len(reports):
            due, r = reports[self.cursor]
            if due+self.report_ns>cutoff:
                break
            oms.apply(r)  # advance cursor only after successful application
            self.cursor += 1
            count += 1
        return count

    @property
    def pending(self):
        return len(self._pending)


class MockSession:
    """Single writer; explicit time advancement and no automatic resume."""
    def __init__(self, oms: OMS, link: MockLink, timeout_ns=100):
        require_int('timeout_ns', timeout_ns, 1)
        self.oms, self.link, self.timeout_ns = oms, link, timeout_ns
        self.deadlines = {}

    def advance(self, now):
        self.link.advance(now)
        self.oms.watchdog(now)
        # Resolve reports at or before each deadline before declaring a timeout.
        # A large virtual-time jump must not hide an earlier missing ACK.
        for client_id, deadline in sorted(tuple(self.deadlines.items()), key=lambda x:x[1]):
            if deadline > now:
                break
            self.link.poll(self.oms, deadline)
            o = next(o for o in self.oms.orders if o.client_id==client_id)
            if o.state in (State.SENT, State.CANCEL_PENDING):
                self.oms.timeout(client_id)
            self.deadlines.pop(client_id)
        self.link.poll(self.oms)
        for o in self.oms.orders:
            if o.state not in (State.SENT, State.CANCEL_PENDING):
                self.deadlines.pop(o.client_id,None)

    def market(self, snapshot, now):
        # First snapshot must initialize freshness before watchdog runs.
        self.link.advance(now)
        self.link.venue.market = snapshot
        self.oms.market(snapshot, now, now)
        self.advance(now)

    def submit(self, intent, now, outcome=Outcome.NORMAL):
        if not isinstance(outcome, Outcome):
            raise ValueError('invalid outcome')
        self.advance(now)
        if not self.link.connected:
            self.oms.halt('transport_disconnected')
            raise ValueError('disconnected')
        o = self.oms.submit(intent, now)
        if not self.link.send('submit',o,outcome):
            self.oms.timeout(o.client_id)
        else:
            self.deadlines[o.client_id] = now+self.timeout_ns
        return o.client_id

    def cancel(self, client_id, now, outcome=Outcome.NORMAL):
        if not isinstance(outcome, Outcome):
            raise ValueError('invalid outcome')
        self.advance(now)
        self.oms.cancel(client_id)
        if not self.link.send('cancel',client_id,outcome):
            self.oms.timeout(client_id)
        else:
            self.deadlines[client_id] = now+self.timeout_ns

    def fill(self, client_id, quantity, now, price_ticks=None):
        self.advance(now)
        return self.link.venue.fill(now,client_id,quantity,price_ticks)

    def disconnect(self, now):
        self.advance(now)
        self.link.connected = False
        self.oms.halt('transport_disconnected')
        for o in self.oms.orders:
            if o.remaining:
                self.oms.timeout(o.client_id)
        self.deadlines.clear()

    def reconnect(self, now):
        self.advance(now)
        self.link.connected = True
        self.advance(now)
        # Latch stays closed even if all reports reconcile.

    def cancel_all(self, now):
        self.advance(now)
        self.oms.halt('operator_kill')
        for o in self.oms.orders:
            if o.remaining and not o.cancel_requested:
                self.cancel(o.client_id,now)

    def compare(self):
        """Read-only diagnostic; not a permission to reopen or infer fills."""
        v = self.link.venue
        local = {o.client_id:(o.venue_id,o.intent,o.filled,o.state) for o in self.oms.orders if o.state is not State.ABSENT}
        remote = {o.client_id:(o.venue_id,o.intent,o.filled,o.state) for o in v.orders}
        checks = {'cash':self.oms.cash_units==v.cash_units,'position':self.oms.position==v.position,
                  'fees':self.oms.fees_units==v.fees_units,'orders':local==remote,
                  'stream_drained':self.link.cursor==len(v.reports),'commands_drained':not self.link.pending}
        if not all(checks.values()):
            self.oms.halt('reconciliation_mismatch')
        return checks
