"""Read-only diagnostics for the local mock. No live permission or auto-resume."""
from math import ceil

from .oms import State


def inspect_session(session):
    """Inspect independent mock state without mutating the OMS or reconciling."""
    oms, link = session.oms, session.link
    venue = link.venue
    orders = oms.orders
    remote = venue.orders
    cash, buys, sells = oms.reservations()
    local_map = {o.client_id:(o.venue_id,o.intent,o.filled,o.state) for o in orders if o.state is not State.ABSENT}
    remote_map = {o.client_id:(o.venue_id,o.intent,o.filled,o.state) for o in remote}
    checks = dict(cash=oms.cash_units==venue.cash_units,
                  position=oms.position==venue.position,
                  fees=oms.fees_units==venue.fees_units,
                  orders=local_map==remote_map,
                  stream_drained=link.cursor==len(venue.reports),
                  commands_drained=link.pending==0)
    funding = (0<=cash<=oms.cash_units and 0<=sells<=oms.position
               and 0<=oms.position+buys<=oms.limits.position)
    unknown = sum(o.state is State.UNKNOWN for o in orders)
    local_open = sum(bool(o.remaining) for o in orders)
    remote_open = sum(bool(o.remaining) for o in remote)
    return dict(connected=link.connected, halt_reason=oms.halt_reason,
                position=oms.position, venue_position=venue.position,
                cash_units=oms.cash_units, fees_units=oms.fees_units,
                reserved_cash=cash, reserved_buy=buys, reserved_sell=sells,
                local_open=local_open, venue_open=remote_open, unknown=unknown,
                pending_commands=link.pending, pending_reports=len(venue.reports)-link.cursor,
                funding_ok=funding, checks=checks, reconciled=all(checks.values()),
                shutdown_clean=(link.connected and all(checks.values()) and funding and not unknown
                                and not local_open and not remote_open and cash==buys==sells==0),
                flat=oms.position==venue.position==0)


class LatencySamples:
    """Fixed maximum exact samples. Never silently drop observations."""
    def __init__(self, capacity):
        if type(capacity) is not int or capacity<1:
            raise ValueError('invalid sample capacity')
        self.capacity=capacity
        self.values=[]
    def add(self, ns):
        if type(ns) is not int or ns<0:
            raise ValueError('invalid latency')
        if len(self.values)>=self.capacity:
            raise ValueError('latency sample capacity exceeded')
        self.values.append(ns)
    def summary(self):
        if not self.values:
            raise ValueError('no samples')
        a=sorted(self.values)
        return {'count':len(a), **{key:a[ceil(p*len(a))-1] for key,p in
                                   [('p50_ns',.5),('p95_ns',.95),('p99_ns',.99),('p999_ns',.999)]},
                'max_ns':a[-1]}
