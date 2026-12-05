"""Funded, long-only spot replay on independently anchored historical hours.
No borrowing, live connection, cross-strategy liquidity sharing or invented fills.
Price and quantity are 1e-8 atoms; ledger units are 1e-20 USDT.
"""
from dataclasses import dataclass
from collections import Counter
from .domain import Side, OrderIntent
from .l2 import Depth
from .ledger import ExecutionLedger, FeeSchedule, MONEY_SCALE, DrawdownTracker
from .order_book import Fill
from .queue_replay import QueueVenue, terminal_liquidation
from .l2_features import MicroFeatures
from .quote_ev import NS, Config

USD_UNITS = 10**20
STRATEGIES = ('no_trade', 'fixed_bbo', 'inventory_rank', 'queue_ev', 'passive_cycle')

@dataclass(frozen=True, slots=True)
class PortfolioConfig:
    trial: Config = Config()
    cash_units: int = 10_000 * USD_UNITS
    position_limit: int = 500_000
    loss_limit_units: int = 10 * USD_UNITS
    decision_ns: int = NS
    stale_ns: int = 2 * NS
    exit_after_ns: int = 60 * NS
    drain_ns: int = 5 * NS
    safety_bps: int = 1
    def __post_init__(self):
        for name in ('cash_units','position_limit','loss_limit_units','decision_ns','stale_ns','exit_after_ns','drain_ns','safety_bps'):
            if type(getattr(self,name)) is not int or getattr(self,name)<=0: raise ValueError('invalid '+name)
        if self.position_limit<self.trial.quantity or self.drain_ns<=self.trial.ttl_ns+self.trial.cancel_ns:
            raise ValueError('invalid portfolio bounds')

class SpotAdmission:
    """Independent funding and exposure check, including pending cancels."""
    def __init__(self,cfg): self.cfg=cfg
    def reserved(self,venue):
        b=venue.orders.get(Side.BUY); s=venue.orders.get(Side.SELL)
        return (b.remaining*b.intent.price_ticks*(MONEY_SCALE+self.cfg.trial.maker_bps) if b else 0,
                s.remaining if s else 0, b.remaining if b else 0)
    def reason(self,account,venue,intent):
        cash,base,buy=self.reserved(venue)
        if intent.quantity>self.cfg.trial.quantity: return 'size'
        if intent.side in venue.orders: return 'pending_order'
        opposite=venue.orders.get(Side.SELL if intent.side is Side.BUY else Side.BUY)
        if opposite is not None and (intent.price_ticks>=opposite.intent.price_ticks if intent.side is Side.BUY else intent.price_ticks<=opposite.intent.price_ticks): return 'self_cross'
        if intent.side is Side.BUY:
            if cash+intent.price_ticks*intent.quantity*(MONEY_SCALE+self.cfg.trial.maker_bps)>account.cash_units: return 'cash'
            if account.position+buy+intent.quantity>self.cfg.position_limit: return 'inventory'
        elif base+intent.quantity>account.position: return 'base'
        return None
    def verify(self,account,venue):
        cash,base,buy=self.reserved(venue)
        if not (0<=base<=account.position<=self.cfg.position_limit and cash<=account.cash_units and account.position+buy<=self.cfg.position_limit and account.position==venue.position):
            raise AssertionError('funding/reservation invariant')

def proposals(name, depth, features, account, model, cfg, age_ns):
    if name=='no_trade': return ()
    q=cfg.trial.quantity; out=[]; mid2=depth.bids[0][0]+depth.asks[0][0]
    for side in Side:
        qty=min(q,cfg.position_limit-account.position) if side is Side.BUY else min(q,account.position)
        if qty<=0: continue
        levels=depth.bids if side is Side.BUY else depth.asks
        price=None
        if name=='fixed_bbo': price=levels[0][0]
        elif name=='inventory_rank':
            rank=1 if side is Side.BUY and account.position>=2*q else 0
            price=levels[min(rank,len(levels)-1)][0]
        elif name=='queue_ev':
            # Calibration used exactly q; don't extrapolate to other order sizes.
            if qty!=q or model is None: continue
            candidates=[]
            for rank,(p,ahead) in enumerate(levels[:2]):
                key=features.bucket(side,rank,ahead/q)
                # Nonnegative penalty for increasing inventory, no risk subsidy.
                penalty=max(0., (2*account.position*side.sign*qty+qty*qty)/cfg.position_limit**2)*features.volatility_bps**2
                e=model.estimate(key,penalty)
                if e is not None and e.ev_bps>.1: candidates.append((e.ev_bps,p))
            if candidates: price=max(candidates)[1]
        elif name=='passive_cycle':
            # Entry needs enough midpoint discount for two maker fees plus safety.
            # An inventory-reducing sell normally needs FIFO break-even plus safety.
            fee=cfg.trial.maker_bps
            if side is Side.BUY and account.position==0:
                price=next((p for p,_ in levels if (mid2-2*p)*10000 >= 2*p*(2*fee+cfg.safety_bps)),None)
            elif side is Side.SELL:
                if age_ns>=cfg.exit_after_ns: price=levels[0][0]
                else:
                    remaining=qty; basis=0
                    for lot in account.lots:
                        n=min(remaining,lot.signed_quantity); basis+=n*lot.entry_ticks; remaining-=n
                        if not remaining: break
                    if remaining: raise AssertionError('missing FIFO basis')
                    price=next((p for p,_ in levels if p*qty*(10000-fee)>=basis*(10000+fee+cfg.safety_bps)),None)
        else: raise ValueError('unknown strategy')
        if price is not None: out.append(OrderIntent(side,price,qty))
    return tuple(out)

class Portfolio:
    def __init__(self,name,start,end,model=None,cfg=PortfolioConfig(),policy=None):
        if (name not in STRATEGIES and not callable(policy)) or end-start<=cfg.drain_ns: raise ValueError('invalid experiment')
        self.name,self.start,self.end,self.model,self.cfg=name,start,end,model,cfg
        self.policy=policy
        c=cfg.trial
        self.venue=QueueVenue(cfg.position_limit,c.quantity,c.entry_ns,c.cancel_ns)
        self.ledger=ExecutionLedger({'agent':cfg.cash_units,'market':0},FeeSchedule(c.maker_bps,c.taker_bps))
        self.gate=SpotAdmission(cfg); self.dd=DrawdownTracker(cfg.cash_units)
        self.counts=Counter(); self.expiry={}; self.inventory_since=None; self.halt=None
        self.next_decision=start+5*NS; self.last_depth=None; self.max_position=0; self.buy_qty=self.sell_qty=0
    @property
    def account(self): return self.ledger.account('agent')
    def cancel(self,side):
        if self.venue.cancel(side): self.counts['cancel_requests']+=1
    def _stop(self,reason):
        if self.halt is None: self.halt=reason
        for side in tuple(self.venue.orders): self.cancel(side)
    def timers(self,ts):
        # Process deadlines before a later event, including when no trade occurs.
        deadlines=[]
        for side,order in self.venue.orders.items():
            if order.cancel_at is None: deadlines.append((self.expiry[side],side))
        if self.last_depth is not None and self.halt is None:
            deadlines.append((self.last_depth.timestamp_ns+self.cfg.stale_ns,None))
        for deadline,side in sorted(deadlines,key=lambda x:x[0]):
            if deadline<=ts:
                self.venue.advance_time(max(deadline,self.venue.now))
                if side is None: self._stop('stale_depth')
                else: self.cancel(side)
        self.venue.advance_time(ts)
    def event(self,event,features=None):
        ts=event.timestamp_ns
        if not self.start<=ts<self.end: raise ValueError('event outside session')
        self.timers(ts)
        if isinstance(event,Depth):
            self.venue.observe(event); self.last_depth=event
        else:
            qty=self.venue.trade(event)
            if qty:
                side=Side.SELL if event.aggressor is Side.BUY else Side.BUY
                old=self.account.position; n=self.ledger.fill_count+1
                self.ledger.record(Fill(n,2*n,2*n+1,'agent','market',event.aggressor,event.price,qty))
                self.counts['fills']+=1
                if side is Side.BUY: self.buy_qty+=qty
                else: self.sell_qty+=qty
                if old==0 and self.account.position>0: self.inventory_since=ts
                if self.account.position==0: self.inventory_since=None
        self.gate.verify(self.account,self.venue); self.max_position=max(self.max_position,self.account.position)
        if self.last_depth is None: return
        mark=self.last_depth.bids[0][0]+self.last_depth.asks[0][0]
        equity=self.account.equity_units(mark); dd=self.dd.update(equity)
        if dd>=self.cfg.loss_limit_units or self.cfg.cash_units-equity>=self.cfg.loss_limit_units: self._stop('loss_or_drawdown')
        if not isinstance(event,Depth) or ts<self.next_decision or ts>=self.end-self.cfg.drain_ns or self.halt: return
        self.next_decision=ts+self.cfg.decision_ns; self.counts['decisions']+=1
        flat=self.account.position==0
        self.counts['flat_decisions' if flat else 'inventory_decisions']+=1
        if self.venue.orders: self.counts['busy_decisions']+=1
        age=0 if self.inventory_since is None else ts-self.inventory_since
        intents=(self.policy(event,features,self.account,self.cfg,age) if self.policy is not None else proposals(self.name,event,features,self.account,self.model,self.cfg,age))
        if not intents:
            self.counts['no_proposal_decisions']+=1
            self.counts['flat_no_proposal' if flat else 'inventory_no_proposal']+=1
        for intent in intents:
            self.counts['proposals']+=1
            reason=self.gate.reason(self.account,self.venue,intent)
            if reason: self.counts['reject_'+reason]+=1; continue
            if not self.venue.submit(intent): self.counts['reject_venue']+=1; continue
            self.expiry[intent.side]=ts+self.cfg.trial.ttl_ns; self.counts['submitted']+=1
        self.gate.verify(self.account,self.venue)
    def finish(self):
        if self.last_depth is None: raise ValueError('no market')
        self.timers(self.end)
        if self.venue.orders: raise ValueError('unresolved orders at terminal')
        a=self.account; mark=self.last_depth.bids[0][0]+self.last_depth.asks[0][0]
        self.ledger.verify_invariants(mark); self.gate.verify(a,self.venue)
        liq=terminal_liquidation(a,self.last_depth,self.cfg.trial.taker_bps)
        if a.position!=self.buy_qty-self.sell_qty or a.volume!=self.buy_qty+self.sell_qty: raise AssertionError('volume reconciliation')
        return {'strategy':self.name,'marked_units':liq.marked_units,'liquidated_units':liq.liquidated_units,
                'realized_gross_units':a.realized_gross_units,'unrealized_units':a.unrealized_units(mark),'maker_fee_units':a.fees_units,
                'liquidation_fee_units':liq.taker_fee_units,'remaining_liquidation_atoms':liq.remaining_position,
                'terminal_position_atoms':a.position,'buy_atoms':self.buy_qty,'sell_atoms':self.sell_qty,'paired_atoms':self.sell_qty,
                'max_position_atoms':self.max_position,'max_drawdown_units':self.dd.max_drawdown_units,'halt':self.halt,
                'ambiguous_orders':self.venue.ambiguous,'activation_rejects':self.venue.rejected_activation,'counts':dict(self.counts)}

def replay(events,start,end,model,cfg=PortfolioConfig(),names=STRATEGIES,policies=None):
    policies=policies or {}
    if len(set(names))!=len(names) or set(policies)-set(names) or any(not callable(p) for p in policies.values()): raise ValueError('invalid strategy set')
    portfolios=[Portfolio(name,start,end,model,cfg,policies.get(name)) for name in names]; features=MicroFeatures()
    last=start; counts=Counter()
    for e in events:
        if e.timestamp_ns<last: raise ValueError('event time reversal')
        last=e.timestamp_ns
        if isinstance(e,Depth): f=features.depth(e); counts['depth']+=1
        else: features.trade(e); f=None; counts['trade']+=1
        for p in portfolios: p.event(e,f)
    return dict(counts),[p.finish() for p in portfolios]
