"""Bounded causal online microstructure learning and adaptive passive quotes."""
from dataclasses import dataclass
from math import ceil, floor
from .domain import OrderIntent, Side
from .cost_aware import CostAware, CostPolicy
from .strategy import AdaptiveMarketMaker, StrategyConfig, clip


def order_flow_imbalance(old, new):
    """Cont-style best-quote OFI, normalized by average displayed total depth."""
    if any(x is None for x in (old.best_bid, old.best_ask, new.best_bid, new.best_ask)):
        return 0.0
    e = ((new.bid_size if new.best_bid >= old.best_bid else 0)
         - (old.bid_size if new.best_bid <= old.best_bid else 0)
         - (new.ask_size if new.best_ask <= old.best_ask else 0)
         + (old.ask_size if new.best_ask >= old.best_ask else 0))
    return clip(2*e/max(1,old.bid_size+old.ask_size+new.bid_size+new.ask_size),-1,1)


@dataclass(frozen=True, slots=True)
class OnlineEstimate:
    forecast: float
    error_rms: float
    observations: int
    ofi: float
    weighted_mid_offset: float


class OnlineForecast:
    """Normalized LMS; one-step target is observed before updating prior features.

    Features are bounded, price changes computed as integer differences before
    conversion. Discontinuities discard pending labels. No future tape access.
    """
    def __init__(self):
        self.weights=[0.0]*4
        self.last_step=-1
        self.previous=None
        self.error2=4.0
        self.count=0

    def update(self,o):
        if o.step<=self.last_step: raise ValueError('stale observation')
        contiguous=o.step==self.last_step+1
        self.last_step=o.step
        m=o.market
        if m.best_bid is None or m.best_ask is None:
            self.previous=None
            return OnlineEstimate(0,self.error2**.5,self.count,0,0)
        mid2=m.best_bid+m.best_ask
        ofi=0.0
        if self.previous is not None and contiguous:
            old, oldmid, features, prediction=self.previous
            target=clip((mid2-oldmid)/2,-30,30)
            error=clip(target-prediction,-30,30)
            norm=1+sum(x*x for x in features)
            self.weights=[clip(.999*w+.06*error*x/norm,-6,6) for w,x in zip(self.weights,features)]
            self.error2=.95*self.error2+.05*error*error
            self.count+=1
            ofi=order_flow_imbalance(old,m)
        imbalance=(m.bid_size-m.ask_size)/max(1,m.bid_size+m.ask_size)
        weighted=clip((m.best_ask-m.best_bid)*imbalance/2,-10,10)
        signed=clip(o.previous_signed_volume/max(1,o.previous_total_volume),-1,1)
        features=(1.0,ofi,weighted/10,signed)
        prediction=clip(sum(w*x for w,x in zip(self.weights,features)),-8,8)
        self.previous=(m,mid2,features,prediction)
        # Small-sample shrinkage: avoid treating the first observations as evidence.
        return OnlineEstimate(prediction*min(1,self.count/64),self.error2**.5,self.count,ofi,weighted)


class _OnlineBase:
    def __init__(self,config):
        self.config=config
        self.base=AdaptiveMarketMaker(config)
        self.model=OnlineForecast()
        self.estimate=None

    def quote(self,o):
        proposals=self.base.quote(o)
        estimate=self.estimate=self.model.update(o)
        m=o.market
        if m.best_bid is None or m.best_ask is None: return ()
        result=[]
        for q in proposals:
            s=q.side.sign
            reducing=s*o.position<0
            # Shift away from predicted adverse moves; reduce exposure on that
            # side. Do not force an inventory-reducing order farther away.
            adverse=max(0,-s*estimate.forecast)
            extra=0 if reducing else min(5,ceil(adverse))
            price=q.price_ticks-s*extra
            qty=q.quantity if reducing else max(1,floor(q.quantity/(1+adverse/4)))
            if price>0:
                result.append(OrderIntent(q.side,price,qty))
        return tuple(result)


class OnlineAdaptive(CostAware):
    """Existing fee and inventory controls plus learned side-specific quote shading."""
    def __init__(self,policy=CostPolicy(),config=StrategyConfig()):
        super().__init__(_OnlineBase(config),policy)
