"""Research-inspired empirical quote scoring. Offline calibration, frozen evaluation.
Shadow orders are independent one-share counterfactuals, not simultaneous executions.
"""
from collections import defaultdict
from dataclasses import dataclass
from types import MappingProxyType
from .domain import Side, OrderIntent, require_int
from .historical import RAW_PER_TICK
from .ledger import MONEY_SCALE

OFFSETS = (0, 1, 2, 4, 8, 16, 32)  # ticks outside displayed best; never cross


def state(m):
    if m.best_bid is None or m.best_ask is None:
        return None
    total = m.bid_size + m.ask_size
    diff = m.bid_size - m.ask_size
    imbalance = -1 if 3*diff < -total else 1 if 3*diff > total else 0
    spread = m.best_ask-m.best_bid
    return (imbalance, 0 if spread <= 2 else 1 if spread <= 8 else 2)


def quote_price(m, side, offset):
    return m.best_bid-offset if side is Side.BUY else m.best_ask+offset


@dataclass(frozen=True, slots=True)
class Score:
    opportunities: int
    fills: int
    net_units: int  # aggregate single-share net markout at window end

    @property
    def expected_ticks(self):
        return self.net_units / self.opportunities / MONEY_SCALE if self.opportunities else 0.0

    @property
    def conditional_ticks(self):
        return self.net_units / self.fills / MONEY_SCALE if self.fills else None


def calibrate(events, *, fee_bps=1, latency_ns=1_000_000, refresh_ns=100_000_000, collar=100):
    """Only complete, non-overlapping quote windows; score at last observable mid before expiry.
    Strict-through, no touch fills; cancel on invalid/crossed post-event book.
    Skip windows containing a halt or ending before the deadline (censored).
    """
    require_int('fee_bps',fee_bps); require_int('latency_ns',latency_ns); require_int('refresh_ns',refresh_ns,1); require_int('collar',collar,1)
    if refresh_ns <= latency_ns or fee_bps >= MONEY_SCALE: raise ValueError('invalid calibration config')
    if any(e.timestamp_ns < p.timestamp_ns for p,e in zip(events,events[1:])): raise ValueError('unordered calibration')
    counts=defaultdict(lambda:[0,0,0]); i=0; trading=True
    while i < len(events):
        first=events[i]; m=first.market; st=state(m)
        if first.kind==7: trading=first.price_raw==1
        if not trading or st is None:
            i+=1; continue
        deadline=first.timestamp_ns+refresh_ns; j=i+1
        while j<len(events) and events[j].timestamp_ns<deadline: j+=1
        if j==len(events): break
        block=events[i+1:j]
        if any(e.kind==7 for e in block):
            for e in block:
                if e.kind==7: trading=e.price_raw==1
            i=j; continue
        # An empty window cannot have a fill. Last valid observation is as-of expiry.
        mark=next((e.market for e in reversed(block) if state(e.market) is not None),m)
        mid2=mark.best_bid+mark.best_ask; ref=(m.best_bid+m.best_ask)//2
        for side in Side:
            for offset in OFFSETS:
                price=quote_price(m,side,offset)
                if price<=0 or abs(price-ref)>collar: continue
                filled=False
                for e in block:
                    # Same ordering as timed replay: process trade before post-event cancel.
                    if (e.timestamp_ns>first.timestamp_ns and e.timestamp_ns-first.timestamp_ns>=latency_ns
                        and e.kind==4 and e.size>0 and e.direction==side.sign
                        and side.sign*(price*RAW_PER_TICK-e.price_raw)>0):
                        filled=True; break
                    b=e.market
                    if (state(b) is None or (side is Side.BUY and price>=b.best_ask)
                        or (side is Side.SELL and price<=b.best_bid)
                        or abs(price-(b.best_bid+b.best_ask)//2)>collar): break
                net=(side.sign*(mid2-2*price)*(MONEY_SCALE//2)-price*fee_bps) if filled else 0
                for key in ((st,side,offset),(None,side,offset)):
                    row=counts[key]; row[0]+=1; row[1]+=int(filled); row[2]+=net
        i=j
    return MappingProxyType({k:Score(*v) for k,v in counts.items()})


class EmpiricalQuoteValue:
    """Select positive estimated value with sample support; inventory penalty in ticks.
    Uses only frozen training statistics and current observation. No live order access.
    """
    def __init__(self, scores, *, size=2, limit=10, collar=100, min_samples=30, min_fills=5):
        for name,x in [('size',size),('limit',limit),('collar',collar),('min_samples',min_samples),('min_fills',min_fills)]: require_int(name,x,1)
        self.scores=MappingProxyType(dict(scores)); self.size=size; self.limit=limit; self.collar=collar
        self.min_samples=min_samples; self.min_fills=min_fills

    def quote(self,o):
        m=o.market; st=state(m)
        if st is None: return ()
        out=[]
        for side in Side:
            qty=min(self.size,self.limit-side.sign*o.position)
            if qty<=0: continue
            best=None
            for offset in OFFSETS:
                price=quote_price(m,side,offset)
                if price<=0 or abs(price-o.reference_ticks)>self.collar: continue
                s=self.scores.get((st,side,offset))
                if s is None or s.opportunities<self.min_samples or s.fills<self.min_fills:
                    s=self.scores.get((None,side,offset))
                if s is None or s.opportunities<self.min_samples or s.fills<self.min_fills: continue
                # Never present negative conditional edge as attractive solely due to inventory.
                if s.net_units<=0: continue
                probability=s.fills/s.opportunities
                penalty=2.0*side.sign*o.position/self.limit
                value=s.expected_ticks-probability*penalty
                if value>0 and (best is None or value>best[0]): best=(value,price)
            if best: out.append(OrderIntent(side,best[1],qty))
        return tuple(out)
