"""Experimental causal side-specific adverse-selection estimate, no fitted constants."""
from collections import deque
from math import ceil
from .domain import OrderIntent, Side, require_int
from .strategy import SignalEngine
from .cost_aware import CostPolicy

class PublicMarkout:
    """EWMA of public mid changes after aggressive trades, not candidate fills.
    Label becomes available only after horizon subsequent event indices.
    Positive loss means the passive side is exposed to adverse movement.
    """
    def __init__(self,horizon=16,alpha=.08):
        require_int('horizon',horizon,1)
        if not 0<alpha<=1: raise ValueError('invalid alpha')
        self.horizon=horizon; self.alpha=alpha; self.pending=deque(); self.loss={s:0.0 for s in Side}; self.count={s:0 for s in Side}; self.last=-1
    def update(self,o):
        if o.step<=self.last: raise ValueError('stale observation')
        self.last=o.step; m=o.market
        if m.best_bid is None or m.best_ask is None: return
        mid2=m.best_bid+m.best_ask
        while self.pending and self.pending[0][0]<=o.step:
            due,side,old=self.pending.popleft()
            # Missing observations cannot be interpreted as an exact-horizon label.
            if due!=o.step: continue
            loss=max(-100,min(100,side.sign*(old-mid2)/2))
            self.loss[side]=(1-self.alpha)*self.loss[side]+self.alpha*loss; self.count[side]+=1
        if o.previous_signed_volume:
            side=Side.SELL if o.previous_signed_volume>0 else Side.BUY
            self.pending.append((o.step+self.horizon,side,mid2))

class SelectiveEdge:
    """Quote a small inventory budget with an adverse-selection and cost buffer.
    Not an estimated conditional fill probability or guaranteed future edge.
    """
    def __init__(self,policy=CostPolicy(maker_bps=1,allow_reducing_exception=False), *, size=2, soft_limit=10):
        require_int('size',size,1); require_int('soft_limit',soft_limit,1)
        self.policy=policy; self.size=size; self.soft_limit=soft_limit; self.markout=PublicMarkout(); self.signals=SignalEngine(.12)
    def quote(self,o):
        self.markout.update(o); s=self.signals.update(o); m=o.market
        if m.best_bid is None or m.best_ask is None: return ()
        mid2=m.best_bid+m.best_ask; out=[]
        for side in Side:
            reducing=side.sign*o.position<0
            headroom=abs(o.position) if reducing else self.soft_limit-side.sign*o.position
            qty=min(self.size,headroom)
            if qty<=0: continue
            # Fee allowance uses conservative upper bound within the price collar.
            fee=((o.reference_ticks+self.policy.price_collar_ticks)*self.policy.maker_bps+9999)//10000
            loss=max(0,self.markout.loss[side]); adverse=max(0,-side.sign*s.trend)
            buffer=ceil(fee+self.policy.minimum_edge_ticks+loss+1.5*s.volatility+2*adverse)
            if reducing: buffer=max(fee+self.policy.minimum_edge_ticks,ceil(buffer/2))
            price=(mid2//2-buffer if side is Side.BUY else (mid2+1)//2+buffer)
            price=min(price,m.best_ask-1) if side is Side.BUY else max(price,m.best_bid+1)
            if price>0 and abs(price-o.reference_ticks)<=self.policy.price_collar_ticks:
                out.append(OrderIntent(side,price,qty))
        return tuple(out)
