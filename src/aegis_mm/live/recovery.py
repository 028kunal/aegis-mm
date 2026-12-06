"""Explicit, bounded cancellation-only recovery for the local mock.

No sockets, real venue authority or permission to reopen. Single writer only.
A drained command heap and full report history are mock-specific guarantees;
an exchange's ordinary 'not found' response is NOT equivalent evidence.
"""
from .mock import MockSession, MockLink, MockVenue, Outcome
from .oms import State, TERMINAL


def recover_shutdown(session, now, *, outcome=Outcome.NORMAL):
    """One operator-invoked recovery pass. Never submit orders or infer fills.

    Caller must subsequently advance and check shutdown; a lost retry remains
    unresolved and requires a fresh explicit recovery pass with a new fence.
    """
    if (type(session) is not MockSession or type(session.link) is not MockLink
            or type(session.link.venue) is not MockVenue or not isinstance(outcome, Outcome)):
        raise ValueError('mock recovery only')
    oms, link = session.oms, session.link
    if not oms.halt_reason:
        raise ValueError('recovery requires halted session')
    session.advance(now)
    v = link.venue
    def refuse(reason):
        return dict(accepted=False, reason=reason, absent=(), cancellations=())
    if not link.connected or link.pending or link.cursor != len(v.reports):
        return refuse('command_or_report_fence_incomplete')
    if (oms.cash_units,oms.position,oms.fees_units)!=(v.cash_units,v.position,v.fees_units):
        return refuse('financial_mismatch')
    local={o.client_id:o for o in oms.orders}
    remote={o.client_id:o for o in v.orders}
    if not remote.keys() <= local.keys():
        return refuse('unowned_venue_order')
    absent=[]; working=[]
    # Validate entire snapshot before changing any order or reservation.
    for cid,o in local.items():
        r=remote.get(cid)
        if r is None:
            if o.state is State.ABSENT:
                continue
            if (o.state not in (State.SENT,State.UNKNOWN,State.CANCEL_PENDING)
                    or o.venue_id is not None or o.filled):
                return refuse('unproven_absence')
            absent.append(cid)
            continue
        if (o.venue_id,o.intent,o.filled)!=(r.venue_id,r.intent,r.filled):
            return refuse('order_identity_or_fill_mismatch')
        if r.state in TERMINAL:
            if o.state is not r.state:
                return refuse('terminal_state_mismatch')
        elif r.state in (State.LIVE,State.PARTIAL) and r.remaining and o.remaining:
            if o.state not in (State.LIVE,State.PARTIAL,State.UNKNOWN,State.CANCEL_PENDING):
                return refuse('working_state_mismatch')
            working.append(r)
        else:
            return refuse('working_state_mismatch')
    count=len(v.reports)
    for cid in absent:
        oms.resolve_mock_absent(cid,now,count)
        session.deadlines.pop(cid,None)
    sent=[]
    for r in working:
        # Commit before dispatch. Even a failed retry retains reservations.
        oms.recover_mock_cancel(r.client_id,r.venue_id,r.filled,now,count)
        if link.send('cancel',r.client_id,outcome):
            session.deadlines[r.client_id]=now+session.timeout_ns
        else:
            oms.timeout(r.client_id)
        sent.append(r.client_id)
    return dict(accepted=True,reason='mock_fence_verified',absent=tuple(absent),cancellations=tuple(sent))
