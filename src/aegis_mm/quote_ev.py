"""Independent passive-quote calibration trials and conservative EV estimates.
Counterfactual attempts are NOT a portfolio backtest: candidates share tape liquidity.
All price/quantity inputs are 1e-8 atoms. Bps labels are relative to fill notional.
"""
from dataclasses import dataclass, field
from collections import defaultdict
from copy import deepcopy
from math import isfinite
from .domain import Side, OrderIntent
from .l2 import Depth
from .queue_replay import QueueVenue
from .l2_features import MicroFeatures

NS=10**9
HORIZONS=(100_000_000,NS,5*NS)

@dataclass(frozen=True,slots=True)
class Config:
    quantity: int=100_000 # 0.001 BTC, experimental, not verified venue filter
    entry_ns: int=1_000_000
    cancel_ns: int=1_000_000
    ttl_ns: int=NS
    interval_ns: int=10*NS
    max_label_delay_ns: int=250_000_000
    maker_bps: int=1
    taker_bps: int=1
    def __post_init__(self):
        for name in ('quantity','entry_ns','cancel_ns','ttl_ns','interval_ns','max_label_delay_ns','maker_bps','taker_bps'):
            x=getattr(self,name)
            if type(x) is not int or x<0: raise ValueError('invalid '+name)
        if not self.quantity or not self.ttl_ns or self.entry_ns>=self.ttl_ns or self.interval_ns<=self.ttl_ns+self.cancel_ns+max(HORIZONS)+self.max_label_delay_ns or max(self.maker_bps,self.taker_bps)>10000:
            raise ValueError('invalid trial configuration')

def exit_value(depth,side,quantity):
    """Opposite trade to flatten a single passive fill. None if visible depth insufficient."""
    remaining=quantity; value=0
    for price,qty in depth.bids if side is Side.BUY else depth.asks:
        used=min(remaining,qty); value+=used*price; remaining-=used
        if not remaining: return value
    return None

@dataclass(slots=True)
class FillLabel:
    timestamp_ns: int
    quantity: int
    price: int
    # horizon -> (signed gross midpoint bps, net hypothetical exit bps) or None
    labels: dict=field(default_factory=dict)

class Trial:
    def __init__(self,depth,features,side,rank,cfg):
        self.cfg=cfg; self.side=side; self.rank=rank
        self.price,ahead=(depth.bids if side is Side.BUY else depth.asks)[rank]
        self.bucket=features.bucket(side,rank,ahead/cfg.quantity)
        self.start=depth.timestamp_ns; self.expiry=self.start+cfg.ttl_ns
        self.venue=QueueVenue(cfg.quantity,cfg.quantity,cfg.entry_ns,cfg.cancel_ns)
        self.venue.observe(depth)
        if not self.venue.submit(OrderIntent(side,self.price,cfg.quantity)): raise ValueError('invalid calibration quote')
        self.cancel_sent=False; self.fills=[]; self.activated=False
    def _timer(self,ts):
        if not self.cancel_sent and ts>=self.expiry:
            self.venue.advance_time(self.expiry)
            self.venue.cancel(self.side); self.cancel_sent=True
    def event(self,event):
        ts=event.timestamp_ns; self._timer(ts)
        if isinstance(event,Depth):
            self.venue.observe(event)
            order=self.venue.orders.get(self.side)
            self.activated |= bool(order and order.activated_at is not None)
            mid2=event.bids[0][0]+event.asks[0][0]
            for fill in self.fills:
                for h in HORIZONS:
                    if h in fill.labels or ts<fill.timestamp_ns+h: continue
                    if ts>fill.timestamp_ns+h+self.cfg.max_label_delay_ns:
                        fill.labels[h]=None; continue
                    exit_notional=exit_value(event,self.side,fill.quantity)
                    if exit_notional is None:
                        fill.labels[h]=None; continue
                    entry=fill.price*fill.quantity
                    markout=self.side.sign*5000*(mid2-2*fill.price)/fill.price
                    net=(self.side.sign*(exit_notional-entry)*10000-entry*self.cfg.maker_bps-exit_notional*self.cfg.taker_bps)/entry
                    fill.labels[h]=(markout,net)
        else:
            qty=self.venue.trade(event)
            if qty: self.fills.append(FillLabel(ts,qty,self.price))
    def done(self,ts):
        # No more order fills; all markout horizons resolved or timed out.
        return not self.venue.orders and all(len(f.labels)==len(HORIZONS) or ts>f.timestamp_ns+max(HORIZONS)+self.cfg.max_label_delay_ns for f in self.fills)
    def result(self):
        qty=sum(f.quantity for f in self.fills)
        if qty>self.cfg.quantity or self.venue.position!=self.side.sign*qty: raise AssertionError('trial inventory reconciliation')
        markouts={}; exits={}; missing=False
        for h in HORIZONS:
            valid=[(f.quantity,f.labels[h]) for f in self.fills if f.labels.get(h) is not None]
            count=sum(q for q,_ in valid)
            if count!=qty: missing=True
            markouts[str(h)]=sum(q*x[0] for q,x in valid)/count if count else None
            exits[str(h)]=sum(q*x[1] for q,x in valid)/count if count else None
        return {'bucket':self.bucket,'quantity':self.cfg.quantity,'filled':qty,'activated':self.activated,
                'ambiguous':bool(self.venue.ambiguous),'rejected_activation':bool(self.venue.rejected_activation),
                'missing':missing,'markout_bps':markouts,'exit_net_bps':exits}

@dataclass(slots=True)
class Stats:
    attempts:int=0; activated:int=0; fill_attempts:int=0; ambiguous:int=0; missing:int=0
    offered:int=0; filled:int=0; labeled:int=0
    markout_sum:dict=field(default_factory=lambda:defaultdict(float))
    exit_sum:dict=field(default_factory=lambda:defaultdict(float))
    def add(self,row):
        q,f=row['quantity'],row['filled']
        self.attempts+=1; self.activated+=int(row['activated']); self.fill_attempts+=int(f>0)
        self.ambiguous+=int(row['ambiguous']); self.missing+=int(row['missing']); self.offered+=q; self.filled+=f
        if f and not row['missing']:
            self.labeled+=f
            for h in HORIZONS:
                key=str(h); self.markout_sum[key]+=f*row['markout_bps'][key]; self.exit_sum[key]+=f*row['exit_net_bps'][key]
    def report(self):
        return {'attempts':self.attempts,'activated':self.activated,'fill_attempts':self.fill_attempts,
                'fill_probability':self.fill_attempts/self.attempts if self.attempts else 0.,
                'fill_fraction':self.filled/self.offered if self.offered else 0.,'ambiguous_attempts':self.ambiguous,'missing_label_attempts':self.missing,
                'offered_atoms':self.offered,'filled_atoms':self.filled,'labeled_atoms':self.labeled,
                'conditional_markout_bps':{str(h):self.markout_sum[str(h)]/self.labeled if self.labeled else None for h in HORIZONS},
                'conditional_exit_net_bps':{str(h):self.exit_sum[str(h)]/self.labeled if self.labeled else None for h in HORIZONS},
                'observed_ev_bps':self.exit_sum[str(NS)]/self.offered if self.offered and not self.missing else None}

@dataclass(frozen=True,slots=True)
class Estimate:
    ev_bps: float
    fill_fraction: float
    conditional_net_bps: float
    attempts: int
    fills: int

class QuoteEV:
    """Frozen calibration estimates. No fallback to a lucky single-fill cell.
    Shrink local estimates toward same-side/rank prior; reject ambiguity/missing
    labels above thresholds. Inventory penalty is bps per filled offered quantity.
    Not a live venue or portfolio strategy integration.
    """
    def __init__(self, cells, priors, min_attempts=30,min_fills=10,shrink=30):
        if min_attempts<1 or min_fills<1 or shrink<=0: raise ValueError('invalid support')
        self.cells=deepcopy(dict(cells)); self.priors=deepcopy(dict(priors))
        self.min_attempts=min_attempts; self.min_fills=min_fills; self.shrink=shrink
    def estimate(self,bucket,inventory_penalty_bps=0.):
        if not isfinite(inventory_penalty_bps): raise ValueError('invalid inventory penalty')
        local=self.cells.get(bucket); prior=self.priors.get(bucket[:2])
        if local is None or prior is None: return None
        if any(s.attempts<self.min_attempts or s.fill_attempts<self.min_fills or s.missing or s.ambiguous/s.attempts>.10 or not s.labeled for s in (local,prior)): return None
        l,p=local.report(),prior.report()
        w=local.attempts/(local.attempts+self.shrink)
        f=w*l['fill_fraction']+(1-w)*p['fill_fraction']
        w2=local.fill_attempts/(local.fill_attempts+self.shrink)
        edge=w2*l['conditional_exit_net_bps'][str(NS)]+(1-w2)*p['conditional_exit_net_bps'][str(NS)]
        return Estimate(f*(edge-inventory_penalty_bps),f,edge,local.attempts,local.fill_attempts)
    def choose(self,candidates, min_ev_bps=.1):
        if not isfinite(min_ev_bps) or min_ev_bps<=0: raise ValueError('invalid safety margin')
        scored=[]
        for bucket,penalty in candidates:
            e=self.estimate(bucket,penalty)
            if e is not None and e.ev_bps>min_ev_bps: scored.append((bucket,e))
        return max(scored,key=lambda x:x[1].ev_bps,default=None)

def calibrate(events,start,end,cfg=Config()):
    """One independently anchored hour. Sample on a fixed clock; only causal inputs.
    At most four concurrent counterfactual trials. Never sum their PnL.
    """
    if start>=end: raise ValueError('invalid interval')
    features=MicroFeatures(); cells=defaultdict(Stats); priors=defaultdict(Stats)
    active=[]; next_sample=start+5*NS; last_ts=start; counts=defaultdict(int)
    def record(trial):
        r=trial.result(); cells[r['bucket']].add(r); priors[r['bucket'][:2]].add(r); counts['attempts']+=1
    for event in events:
        ts=event.timestamp_ns
        if not start<=ts<end or ts<last_ts: raise ValueError('invalid event clock')
        last_ts=ts
        for trial in active: trial.event(event)
        remaining=[]
        for trial in active:
            if trial.done(ts): record(trial)
            else: remaining.append(trial)
        active=remaining
        if isinstance(event,Depth):
            counts['depth_messages']+=1; f=features.depth(event)
            if ts>=next_sample:
                while next_sample<=ts: next_sample+=cfg.interval_ns
                if active: counts['skipped_busy_samples']+=1
                elif ts+cfg.ttl_ns+cfg.cancel_ns+max(HORIZONS)+cfg.max_label_delay_ns<end:
                    counts['sampled_observations']+=1
                    for side,levels in ((Side.BUY,event.bids),(Side.SELL,event.asks)):
                        for rank in range(min(2,len(levels))): active.append(Trial(event,f,side,rank,cfg))
        else:
            counts['trade_messages']+=1; features.trade(event)
    if not counts['depth_messages'] or not counts['trade_messages']: raise ValueError('missing book or trade events')
    for trial in active:
        if trial.venue.orders: raise ValueError('hour ended before trial cancellation')
        record(trial)
    return dict(counts),dict(cells),dict(priors)
