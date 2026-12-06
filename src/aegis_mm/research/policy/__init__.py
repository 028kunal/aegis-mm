"""Fixed learned passive policy; no live execution or independent holdout claims."""
from dataclasses import replace, fields
from collections import Counter
from math import isfinite
from ...domain import Side, OrderIntent
from ...l2 import Depth
from ...l2_portfolio import Portfolio, PortfolioConfig
from ...quote_ev import NS, Config
from ..signals import Signals
from ..learning import Model, N, validate

NAMES=('no_trade','fixed_bbo','inventory_rank','ml_constant','ml_simple','ml_continuous')
INDICES={'constant':(), 'simple':(0,1,2,3,4,5,6), 'continuous':tuple(range(N))}
DAYS=('2026-11-02','2026-11-03')

def config():
    return replace(PortfolioConfig(), decision_ns=10*NS)

def load_model(data,indices):
    if set(data)!={f.name for f in fields(Model)}: raise ValueError('model schema')
    m=Model(**{k:tuple(v) if isinstance(v,list) else v for k,v in data.items()})
    if m.indices!=indices or len(m.means)!=len(indices) or len(m.scales)!=len(indices): raise ValueError('model feature mapping')
    if any(len(v)!=len(indices)+1 for v in (m.fill,m.fraction,m.net,m.markout)): raise ValueError('model coefficient dimensions')
    if not all(isfinite(x) for v in (m.means,m.scales,m.fill,m.fraction,m.net,m.markout) for x in v) or any(s<=0 for s in m.scales): raise ValueError('invalid coefficients')
    if type(m.attempts) is not int or type(m.labeled_fills) is not int or not 30<=m.labeled_fills<=m.attempts: raise ValueError('model support')
    return m

def missing_audit(rows):
    validate(rows)
    filled=sum(r['filled'] for r in rows)
    flagged=sum(r['filled'] for r in rows if r['missing'])
    absent=sum(r['filled'] for r in rows if r['filled'] and (r['net'] is None or r['markout'] is None))
    # A non-null target can still have incomplete partial-fill coverage. Never relabel it.
    return {'attempts':len(rows),'filled_attempts':sum(bool(r['filled']) for r in rows),'filled_atoms':filled,
            'flagged_attempts':sum(r['missing'] for r in rows),'flagged_atoms':flagged,
            'target_absent_atoms':absent,'flagged_fraction':flagged/filled if filled else None,
            'acceptable':filled>0 and 100*flagged<=filled}

class LearnedCycle:
    def __init__(self,model): self.model=model; self.counts=Counter()
    def __call__(self,depth,frame,account,cfg,age_ns):
        q=cfg.trial.quantity; fee=cfg.trial.maker_bps
        if account.position:
            qty=min(q,account.position)
            if age_ns>=cfg.exit_after_ns:
                self.counts['timeout_exit']+=1
                return (OrderIntent(Side.SELL,depth.asks[0][0],qty),)
            basis=0; remaining=qty
            for lot in account.lots:
                n=min(remaining,lot.signed_quantity);basis+=n*lot.entry_ticks;remaining-=n
                if not remaining: break
            if remaining: raise ValueError('missing FIFO basis')
            # Exact maker fee on both legs plus 0.25 bp gross entry-notional margin.
            price=next((p for p,_ in depth.asks if 4*p*qty*(10000-fee)>=basis*(40000+4*fee+1)),None)
            return () if price is None else (OrderIntent(Side.SELL,price,qty),)
        if frame is None or not frame.ready: self.counts['warmup']+=1;return ()
        candidates=[]
        for rank,(p,_) in enumerate(depth.bids[:2]):
            x=frame.quote_vector(Side.BUY,rank,q)
            if any(abs((x[i]-m)/s)>5 for i,m,s in zip(self.model.indices,self.model.means,self.model.scales)):
                self.counts['out_of_support']+=1;continue
            pred=self.model.predict(x)
            # Markout is already relative to entry price (includes spread capture).
            # Passive-exit proxy only, not a learned round-trip return. No added spread.
            # Use one-second forecast and charge two maker fees + margin + volatility penalty.
            vol=frame.windows[1].volatility_bps
            conditional=pred['conditional_markout_bps']-2*fee-.25-.25*vol
            ev=pred['p_fill']*pred['conditional_fraction']*conditional
            if conditional>0 and ev>.01: candidates.append((ev,-rank,p))
            else: self.counts['edge_reject']+=1
        if not candidates: return ()
        self.counts['entry_proposed']+=1
        return (OrderIntent(Side.BUY,max(candidates)[2],q),)

def replay(stream,start,end,models,cfg=None):
    cfg=cfg or config();signals=Signals()
    policies={f'ml_{n}':LearnedCycle(models[n]) for n in INDICES}
    portfolios=[Portfolio(n,start,end,None,cfg,policies.get(n)) for n in NAMES]
    counts=Counter()
    for e in stream:
        frame=signals.push(e);counts['depth' if isinstance(e,Depth) else 'trade']+=1
        for p in portfolios:p.event(e,frame if p.policy else None)
    return dict(counts),[p.finish() for p in portfolios],{n:dict(p.counts) for n,p in policies.items()}

def assess(sessions,audits):
    hours=[s['hour'] for s in sessions]
    if len(hours)!=len(set(hours)) or set(h[:10] for h in hours)!=set(DAYS): raise ValueError('invalid diagnostic coverage')
    by={n:[] for n in NAMES}
    for s in sessions:
        if len(s['results'])!=len(NAMES) or {r['strategy'] for r in s['results']}!=set(NAMES): raise ValueError('unmatched outcomes')
        for r in s['results']:
            if r['strategy']=='no_trade' and (r['liquidated_units']!=0 or r['paired_atoms']!=0 or r['counts'].get('fills',0)): raise ValueError('invalid baseline')
            by[r['strategy']].append((s['hour'][:10],r))
    def metrics(name):
        pairs=by[name]; rows=[r for _,r in pairs];complete=all(r['liquidated_units'] is not None for r in rows)
        daily={d:sum(r['liquidated_units'] for day,r in pairs if day==d) if all(r['liquidated_units'] is not None for day,r in pairs if day==d) else None for d in DAYS}
        return {'daily':daily,'total':sum(daily.values()) if complete else None,'paired':sum(r['paired_atoms'] for r in rows),'fills':sum(r['counts'].get('fills',0) for r in rows),'paired_bound':sum(r['realized_gross_units']-r['maker_fee_units'] for r in rows),'paired_every_day':all(sum(r['paired_atoms'] for day,r in pairs if day==d)>0 for d in DAYS),'safe':complete and not any(r['halt'] is not None for r in rows)}
    m={n:metrics(n) for n in NAMES}; a=m['ml_continuous']
    gates={'coverage':all(sum(h.startswith(d) for h in hours)>=18 for d in DAYS), 'label_quality':set(audits)=={'2026-11-01',*DAYS} and all(v['acceptable'] for v in audits.values()),
           'positive_both_days':all(v is not None and v>0 for v in a['daily'].values()),'paired_every_day':a['paired_every_day'], 'at_least_100_fills':a['fills']>=100,'at_least_0_01_btc_paired':a['paired']>=1_000_000,'positive_paired_bound':a['paired_bound']>0,'safe':a['safe'],
           'beats_matched_baselines':all(a['total'] is not None and m[n]['total'] is not None and a['total']>m[n]['total'] for n in NAMES if n!='ml_continuous')}
    return m,gates,all(gates.values())
