"""Causal multi-horizon L2 signals with bounded state, not a trained trading policy.

OFI uses rank-wise quote changes (not order-level cancellation identification).
All times are collector receive times. Exponential decay is in elapsed time;
trade pressure and event OFI are dimensionless; volatility is decayed squared
midpoint returns, not annualized. No labels or future observations enter frames.
"""
from dataclasses import dataclass
from math import exp, log, sqrt, isfinite, log1p
from ..domain import Side, require_int
from ..l2 import Depth
from ..queue_replay import TapeTrade

HORIZONS = (250_000_000, 1_000_000_000, 5_000_000_000)
LEVELS = (1, 5, 10)
MAX_DEPTH_GAP = 2_000_000_000
WARMUP = 5_000_000_000

@dataclass(frozen=True, slots=True)
class Window:
    ofi: float
    trade_imbalance: float
    volatility_bps: float
    drift_bps: float

@dataclass(frozen=True, slots=True)
class SignalFrame:
    timestamp_ns: int
    sequence: int
    midpoint2: int
    spread_bps: float
    microprice_offset_bps: float
    depth_imbalance: tuple[float, ...]
    windows: tuple[Window, ...]
    ready: bool
    bids: tuple[tuple[int, int], ...]
    asks: tuple[tuple[int, int], ...]

    def quote_vector(self, side, rank, quantity):
        """Features for an actual observed price level; no future fill information."""
        if not self.ready: raise ValueError('feature warmup incomplete')
        if not isinstance(side, Side): raise ValueError('invalid side')
        require_int('rank', rank); require_int('quantity', quantity, 1)
        levels = self.bids if side is Side.BUY else self.asks
        if rank >= len(levels): raise ValueError('unobserved quote level')
        p, q = levels[rank]; s = side.sign
        values = (self.spread_bps, s*self.microprice_offset_bps,
                  s*10000*(self.midpoint2-2*p)/self.midpoint2,
                  log1p(q/quantity), float(rank), float(s),
                  *(s*x for x in self.depth_imbalance),
                  *(x for w in self.windows for x in (s*w.ofi, s*w.trade_imbalance, w.volatility_bps, s*w.drift_bps)))
        if not all(map(isfinite, values)): raise ValueError('nonfinite feature')
        return values

FEATURE_NAMES = ('spread_bps','signed_microprice_bps','distance_bps','log_queue_ratio','rank','side',
                 *(f'signed_depth_imbalance_{n}' for n in LEVELS),
                 *(f'{name}_{h//1_000_000}ms' for h in HORIZONS for name in ('signed_ofi','signed_trade_imbalance','volatility_bps','signed_drift_bps')))


def rank_ofi(old, new):
    """Rank-matched OFI over common visible ranks; missing ranks are not zero orders."""
    total = weight = 0.
    for i, ((ob, oqb), (oa, oqa), (b, qb), (a, qa)) in enumerate(zip(old.bids, old.asks, new.bids, new.asks)):
        e = (qb if b>=ob else 0)-(oqb if b<=ob else 0)-(qa if a<=oa else 0)+(oqa if a>=oa else 0)
        w = 1/(i+1)
        total += w*max(-1., min(1., 2*e/(qb+qa+oqb+oqa)))
        weight += w
        if i+1 == LEVELS[-1]: break
    return total/weight if weight else 0.


class Signals:
    """Single writer; fixed-size accumulators, strict ordered input, latch on fault.
    A long depth gap resets all estimates and warmup; does not bridge market states.
    Trade-before-depth ties match the existing receive-time replay convention.
    """
    def __init__(self):
        self.now = self.first = self.last_trade = None
        self.old = None
        self.faulted = False
        self.resets = 0
        self._state = [[0.]*6 for _ in HORIZONS] # OFI sum, count, signed/total trades, squared return, return

    def _advance(self, ts):
        if self.now is not None and ts < self.now: raise ValueError('signal time reversal')
        if self.now is not None:
            dt = ts-self.now
            for h, state in zip(HORIZONS, self._state):
                d = exp(-log(2)*dt/h)
                for i in range(len(state)): state[i] *= d
        self.now = ts

    def push(self, event):
        if self.faulted: raise ValueError('signal stream faulted')
        try:
            if not isinstance(event, (Depth, TapeTrade)): raise ValueError('invalid signal event')
            self._advance(event.timestamp_ns)
            if isinstance(event, TapeTrade):
                if self.last_trade is not None and event.trade_id != self.last_trade+1: raise ValueError('signal trade discontinuity')
                if self.old is not None and event.timestamp_ns == self.old.timestamp_ns: raise ValueError('trade after equal-time depth')
                self.last_trade = event.trade_id
                # No pre-anchor or stale-book trade information enters a new segment.
                if self.old is not None and self.now-self.old.timestamp_ns <= MAX_DEPTH_GAP:
                    for state in self._state:
                        state[2] += event.aggressor.sign*event.quantity; state[3] += event.quantity
                return None
            if not event.bids or not event.asks: raise ValueError('empty signal depth')
            if self.old is not None and event.sequence != self.old.sequence+1: raise ValueError('signal depth discontinuity')
            mid2 = event.bids[0][0]+event.asks[0][0]
            if self.old is None or self.now-self.old.timestamp_ns > MAX_DEPTH_GAP:
                self.resets += int(self.old is not None)
                self._state = [[0.]*6 for _ in HORIZONS]; self.first = self.now
            else:
                oldmid = self.old.bids[0][0]+self.old.asks[0][0]
                r = 10000*(mid2-oldmid)/oldmid
                ofi = rank_ofi(self.old,event)
                for state in self._state:
                    state[0] += ofi; state[1] += 1
                    state[4] += r*r; state[5] += r
            self.old = event
            b,qb = event.bids[0]; a,qa = event.asks[0]
            imbalances = []
            for n in LEVELS:
                # Use the same number of ranks on each side when depth is shallow.
                k = min(n,len(event.bids),len(event.asks))
                buy = sum(q for _,q in event.bids[:k]); sell = sum(q for _,q in event.asks[:k])
                imbalances.append((buy-sell)/(buy+sell))
            windows = tuple(Window(s[0]/s[1] if s[1] else 0.,s[2]/s[3] if s[3] else 0.,sqrt(s[4]),s[5]) for s in self._state)
            return SignalFrame(self.now,event.sequence,mid2,20000*(a-b)/mid2,10000*(a-b)*(qb-qa)/(mid2*(qb+qa)),tuple(imbalances),windows,self.now-self.first>=WARMUP,event.bids,event.asks)
        except (ValueError, TypeError, OverflowError):
            self.faulted = True
            raise
