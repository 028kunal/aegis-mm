"""Calibration-only causal quote labels and deterministic, dependency-free models.
Counterfactual quote attempts share tape; predictions are not portfolio PnL.
"""
from dataclasses import dataclass
from math import exp, log, sqrt, isfinite
from .signals import Signals, FEATURE_NAMES
from ..quote_ev import Trial, Config, NS, HORIZONS
from ..domain import Side
from ..l2 import Depth

N = len(FEATURE_NAMES)
RANKS = (0, 1)
TARGET = str(NS)

class _Bucket:
    def bucket(self, side, rank, queue_ratio):
        return (side.value, rank)


def label_events(stream, start, end, cfg=Config()):
    """Freeze the vector before sending each hypothetical quote. No overlapping samples."""
    signals = Signals(); active = []; rows = []; next_sample = start+5*NS
    def collect(t, vector):
        r = t.result()
        rows.append({'ts':t.start,'x':vector,'quantity':r['quantity'],'filled':r['filled'],
                     'ambiguous':r['ambiguous'],'activated':r['activated'],
                     'markout':r['markout_bps'][TARGET], 'net':r['exit_net_bps'][TARGET],
                     'missing':r['missing']})
    for e in stream:
        ts = e.timestamp_ns
        if not start <= ts < end: raise ValueError('event outside label interval')
        pending = []
        for t,x in active:
            t.event(e)
            if t.done(ts): collect(t,x)
            else: pending.append((t,x))
        active = pending
        frame = signals.push(e)
        if frame is None or not frame.ready or ts < next_sample: continue
        while next_sample <= ts: next_sample += cfg.interval_ns
        if active or ts+cfg.ttl_ns+cfg.cancel_ns+max(HORIZONS)+cfg.max_label_delay_ns>=end: continue
        for side, levels in ((Side.BUY,e.bids),(Side.SELL,e.asks)):
            for rank in RANKS:
                if rank < len(levels):
                    x=frame.quote_vector(side,rank,cfg.quantity)
                    active.append((Trial(e,_Bucket(),side,rank,cfg),x))
    for t,x in active:
        if t.venue.orders: raise ValueError('unresolved quote at end of hour')
        collect(t,x)
    if not rows: raise ValueError('no labels')
    rows.sort(key=lambda r:r['ts'])
    return rows


def validate(rows):
    if not rows: raise ValueError('empty rows')
    for r in rows:
        if len(r['x'])!=N or not all(isfinite(x) for x in r['x']): raise ValueError('invalid vector')
        q,f=r['quantity'],r['filled']
        if type(q) is not int or type(f) is not int or not 0<=f<=q or q<=0: raise ValueError('invalid fill quantity')
        if any(type(r[k]) is not bool for k in ('ambiguous','activated','missing')): raise ValueError('invalid flags')
        if f and not r['activated']: raise ValueError('fill without activation')
        if f and not r['missing'] and not all(v is not None and isfinite(v) for v in (r['net'],r['markout'])): raise ValueError('invalid labels')
        if not f and any(r[k] is not None for k in ('net','markout')): raise ValueError('no-fill has markout')


def sigmoid(z):
    return 1/(1+exp(-max(-40.,min(40.,z))))


def dot(a,b): return sum(x*y for x,y in zip(a,b))


def solve(a,b):
    """Pivoted elimination on small ridge normal equations."""
    m=[list(r)+[v] for r,v in zip(a,b)]; n=len(b)
    for i in range(n):
        j=max(range(i,n),key=lambda j:abs(m[j][i])); m[i],m[j]=m[j],m[i]
        p=m[i][i]
        if abs(p)<1e-12: raise ValueError('singular regression')
        m[i]=[v/p for v in m[i]]
        for j in range(n):
            if j!=i:
                w=m[j][i]; m[j]=[u-w*v for u,v in zip(m[j],m[i])]
    return tuple(r[-1] for r in m)


def ridge(x,y,w,penalty=.1):
    n=len(x[0]); total=sum(w)
    a=[[0.]*n for _ in range(n)]; b=[0.]*n
    for row,v,weight in zip(x,y,w):
        for i in range(n):
            b[i]+=weight*row[i]*v
            for j in range(i+1): a[i][j]+=weight*row[i]*row[j]
    for i in range(n):
        for j in range(i): a[j][i]=a[i][j]
        a[i][i]+=penalty*total if i else 0.
    return solve(a,b)


def logistic(x,y,steps=60,penalty=.02):
    n=len(x[0]); mean=(sum(y)+.5)/(len(y)+1)
    b=[log(mean/(1-mean))]+[0.]*(n-1)
    for _ in range(steps):
        g=[0.]*n
        for row,t in zip(x,y):
            err=sigmoid(dot(row,b))-t
            for i,v in enumerate(row): g[i]+=err*v
        for i in range(n): b[i]-=.25*(g[i]/len(y)+(penalty*b[i] if i else 0.))
    return tuple(b)

@dataclass(frozen=True,slots=True)
class Model:
    indices: tuple
    means: tuple
    scales: tuple
    fill: tuple
    fraction: tuple
    net: tuple
    markout: tuple
    attempts: int
    labeled_fills: int
    def transform(self,x):
        if len(x)!=N or not all(isfinite(v) for v in x): raise ValueError('invalid prediction vector')
        return (1.,*(max(-5.,min(5.,(x[i]-m)/s)) for i,m,s in zip(self.indices,self.means,self.scales)))
    def predict(self,x):
        z=self.transform(x); p=sigmoid(dot(z,self.fill)); fraction=sigmoid(dot(z,self.fraction)); edge=dot(z,self.net)
        return {'p_fill':p,'conditional_fraction':fraction,'conditional_net_bps':edge,
                'conditional_markout_bps':dot(z,self.markout),'ev_bps':p*fraction*edge}


def fit(rows, indices=tuple(range(N))):
    validate(rows)
    if len(set(indices))!=len(indices) or any(type(i) is not int or not 0<=i<N for i in indices): raise ValueError('invalid feature indices')
    labeled=[r for r in rows if r['filled'] and not r['missing']]
    if len(labeled)<30 or len(rows)-sum(bool(r['filled']) for r in rows)<30: raise ValueError('insufficient model support')
    means=tuple(sum(r['x'][i] for r in rows)/len(rows) for i in indices)
    scales=tuple(max(1e-9,sqrt(sum((r['x'][i]-m)**2 for r in rows)/len(rows))) for i,m in zip(indices,means))
    model=Model(indices,means,scales,(),(),(),(),len(rows),len(labeled))
    x=[model.transform(r['x']) for r in rows]; y=[float(bool(r['filled'])) for r in rows]
    xx=[model.transform(r['x']) for r in labeled]; frac=[r['filled']/r['quantity'] for r in labeled]
    # Edge regressions are weighted by filled fraction, not by raw fill-event count.
    return Model(indices,means,scales,logistic(x,y),logistic(xx,frac),
                 ridge(xx,[r['net'] for r in labeled],frac),ridge(xx,[r['markout'] for r in labeled],frac),len(rows),len(labeled))


def evaluate(model,rows):
    validate(rows); n=len(rows); bs=ll=frac_abs=0.; weight=net_abs=mark_abs=0.; bins=[[0,0.,0] for _ in range(10)]
    selected=selected_missing=selected_fills=0; selected_value=0.; missing=0
    for r in rows:
        p=model.predict(r['x']); prob=p['p_fill']; y=int(r['filled']>0); f=r['filled']/r['quantity']
        frac_abs+=abs(prob*p['conditional_fraction']-f)
        bs+=(prob-y)**2; ll-=y*log(max(prob,1e-15))+(1-y)*log(max(1-prob,1e-15))
        b=bins[min(9,int(prob*10))]; b[0]+=1;b[1]+=prob;b[2]+=y
        valid=not r['missing']; missing+=int(not valid)
        if y and valid:
            weight+=f; net_abs+=f*abs(p['conditional_net_bps']-r['net']);mark_abs+=f*abs(p['conditional_markout_bps']-r['markout'])
        # Diagnostic only, fixed a priori margin, not tradable portfolio PnL.
        if p['ev_bps']>.01:
            selected+=1; selected_fills+=y;selected_missing+=int(not valid)
            if y and valid: selected_value+=f*r['net']
    return {'attempts':n,'fill_attempts':sum(bool(r['filled']) for r in rows),'missing':missing,
            'ambiguous':sum(r['ambiguous'] for r in rows),'brier':bs/n,'log_loss':ll/n,
            'offered_fraction_mae':frac_abs/n,
            'conditional_net_mae_bps':net_abs/weight if weight else None,
            'conditional_markout_mae_bps':mark_abs/weight if weight else None,
            'calibration_bins':[{'n':a,'mean_p':b/a if a else None,'actual':c/a if a else None} for a,b,c in bins],
            'selected_attempts':selected,'selected_fills':selected_fills,'selected_missing':selected_missing,
            'selected_observed_ev_bps':selected_value/selected if selected and not selected_missing else None}
