"""Optional local monotonic freshness watchdog around the quote-only boundary."""
from .adapter import QuoteBatch, QuoteSession
from .domain import require_int


class TimedQuoteSession:
    """Caller supplies receipt/now timestamps from one local monotonic clock.

    No background thread or venue transport. On halt caller must cancel orders
    and reconcile fills. Receipt age does not measure upstream exchange latency.
    """
    def __init__(self,session: QuoteSession, *, max_age_ns=100_000_000):
        if not isinstance(session,QuoteSession): raise ValueError('invalid session')
        require_int('max_age_ns',max_age_ns,1)
        self.session=session; self.max_age_ns=max_age_ns; self.last_received=None; self.last_now=None

    def _halt(self,reason):
        self.session.gate.halt(reason)
        return QuoteBatch(halt_reason=self.session.gate.halt_reason)

    def _clock(self,now):
        require_int('now_ns',now)
        if self.last_now is not None and now<self.last_now: raise ValueError('clock moved backwards')
        self.last_now=now

    def decide(self,observation, *, received_ns, now_ns, cancel_confirmed):
        if self.session.gate.halt_reason: return QuoteBatch(halt_reason=self.session.gate.halt_reason)
        try:
            require_int('received_ns',received_ns)
            self._clock(now_ns)
            if received_ns>now_ns or (self.last_received is not None and received_ns<self.last_received):
                raise ValueError('invalid receipt time')
        except ValueError: return self._halt('invalid_local_clock')
        if now_ns-received_ns>self.max_age_ns: return self._halt('market_data_timeout')
        self.last_received=received_ns
        return self.session.decide(observation,cancel_confirmed=cancel_confirmed)

    def watchdog(self, *, now_ns):
        """Call from the event loop even during feed silence; returns halt reason."""
        if self.session.gate.halt_reason: return self.session.gate.halt_reason
        try: self._clock(now_ns)
        except ValueError: return self._halt('invalid_local_clock').halt_reason
        if self.last_received is None or now_ns-self.last_received>self.max_age_ns:
            return self._halt('market_data_timeout').halt_reason
        return None
