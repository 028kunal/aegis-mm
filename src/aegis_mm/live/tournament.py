"""Offline automatic strategy driver; illustrative rules, not Yubi's rules.

All clocks are virtual nanoseconds. Only new submissions consume the mock
policy's rate budget; safety cancellations are deliberately exempt. The OMS
remains the final independent risk gate. The driver is never a live gateway.
"""
from collections import deque
from dataclasses import dataclass

from ..domain import MarketSnapshot, OrderIntent, Side, require_int
from ..ledger import MONEY_SCALE
from ..simulator import Observation


@dataclass(frozen=True, slots=True)
class TournamentPolicy:
    instrument: str = 'MOCK'
    start_ns: int = 0
    end_ns: int = 1_000_000_000
    max_new_orders: int = 1000
    rate_window_ns: int = 1_000_000
    max_new_per_window: int = 10
    max_quantity: int = 5
    max_notional_units: int = 100_000 * MONEY_SCALE
    max_proposals: int = 2

    def __post_init__(self):
        if not isinstance(self.instrument, str) or not self.instrument.strip():
            raise ValueError('invalid instrument')
        require_int('start_ns', self.start_ns)
        for name in ('end_ns','max_new_orders','rate_window_ns','max_new_per_window',
                     'max_quantity','max_notional_units','max_proposals'):
            require_int(name,getattr(self,name),1)
        if self.end_ns <= self.start_ns:
            raise ValueError('invalid session interval')


class TournamentRunner:
    """One fresh strategy, one funded long-only mock session, one logical writer.

    Cancel-confirm-before-requote: no replacement is sent while ANY prior
    order has unresolved quantity. No inferred fills or automatic unhalting.
    Optional previous interval trade-flow is caller-observed; own markout is
    unavailable and supplied as zero, so this is not signal parity with replay.
    """
    def __init__(self, session, strategy, policy=TournamentPolicy()):
        if not isinstance(policy,TournamentPolicy):
            raise ValueError('invalid tournament policy')
        if session.oms.orders or session.oms.halt_reason:
            raise ValueError('requires fresh, unhalted session')
        self.session,self.strategy,self.policy=session,strategy,policy
        self._recent=deque()
        self.attempts=self.accepted=self.rejected=self.decisions=0
        self._seen=False

    def _cancel_open(self, now):
        for o in self.session.oms.orders:
            if o.remaining and not o.cancel_requested:
                self.session.cancel(o.client_id,now)

    def stop(self, now, reason='tournament_end'):
        self.session.oms.halt(reason)
        self.session.advance(now)
        self._cancel_open(now)

    def _permit(self, intent, now):
        p=self.policy
        while self._recent and self._recent[0]<=now-p.rate_window_ns:
            self._recent.popleft()
        return (self.attempts<p.max_new_orders and len(self._recent)<p.max_new_per_window
                and intent.quantity<=p.max_quantity
                and intent.quantity*intent.price_ticks*MONEY_SCALE<=p.max_notional_units)

    def on_market(self, instrument, snapshot, now, signed_volume=0, total_volume=0):
        """Submit only from fresh received observations; return accepted IDs."""
        try:
            require_int('now',now)
            require_int('total_volume',total_volume)
            if (type(signed_volume) is not int or abs(signed_volume)>total_volume
                or not isinstance(snapshot,MarketSnapshot) or instrument!=self.policy.instrument):
                raise ValueError('invalid tournament observation')
            if self._seen:
                self.session.advance(now)  # stale prior feed cannot be masked by a new snapshot
            self.session.market(snapshot,now)
            self._seen=True
            if now>=self.policy.end_ns:
                self.stop(now)
                return ()
            if self.session.oms.halt_reason:
                self._cancel_open(now)
                return ()
            if now<self.policy.start_ns:
                return ()
            if any(o.remaining for o in self.session.oms.orders):
                self._cancel_open(now)
                return ()
            if snapshot.best_bid is None or snapshot.best_ask is None:
                return ()
            oms=self.session.oms
            mid2=snapshot.best_bid+snapshot.best_ask
            obs=Observation(snapshot.sequence,snapshot,mid2//2,oms.position,oms.cash_units,
                            oms.cash_units+oms.position*mid2*(MONEY_SCALE//2),signed_volume,total_volume)
            proposals=self.strategy.quote(obs)
            self.decisions+=1
            if (not isinstance(proposals,tuple) or len(proposals)>self.policy.max_proposals
                or any(not isinstance(q,OrderIntent) for q in proposals)):
                raise ValueError('invalid strategy proposals')
            ids=[]
            for q in proposals:
                if oms.halt_reason:
                    break
                # Convert a potentially signed-inventory strategy to funded long-only.
                if q.side is Side.SELL:
                    available=oms.position-oms.reservations()[2]
                    if available<=0:
                        self.rejected+=1
                        continue
                    q=OrderIntent(q.side,q.price_ticks,min(q.quantity,available))
                if not self._permit(q,now):
                    self.rejected+=1
                    continue
                self.attempts+=1
                self._recent.append(now)
                try:
                    cid=self.session.submit(q,now)
                except ValueError:
                    self.rejected+=1
                    if oms.halt_reason:
                        break
                    continue
                ids.append(cid)
                self.accepted+=1
            if oms.halt_reason:
                self._cancel_open(now)
            return tuple(ids)
        except Exception:
            # A failed journal cannot safely dispatch further commands; caller
            # must stop the transport and reconcile. Never swallow the error.
            self.session.oms.halt('tournament_driver_failure')
            if type(now) is int and now>=self.session.link.now:
                self._cancel_open(now)
            raise

    def heartbeat(self, now):
        """Caller drives time even without market events; no autonomous timer."""
        self.session.advance(now)
        if now>=self.policy.end_ns:
            self.stop(now)
        elif self.session.oms.halt_reason:
            self._cancel_open(now)
