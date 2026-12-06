"""Direct cycle-return diagnostic; fixed, non-overlapping 120-second blocks.
Each candidate uses a separate counterfactual funded portfolio. Evaluation chooses
at most one candidate per block, before its outcomes are considered. No live orders.
"""
from dataclasses import dataclass, replace
from math import isfinite, sqrt
from ...domain import Side, OrderIntent
from ...l2 import Depth
from ...l2_cycle import CyclePolicy, config as base_config
from ...l2_portfolio import Portfolio
from ...quote_ev import NS
from ..signals import Signals, FEATURE_NAMES
from ..learning import ridge, dot

BLOCK = 120 * NS
ACTIONS = ('touch', 'second', 'discount_1bps')
DAYS = ('2026-11-01', '2026-11-02', '2026-11-03')
MODELS = {'simple': (0, 1, 2, 3, 4, 6), 'continuous': tuple(range(len(FEATURE_NAMES)))}
MARGIN = .01  # offered-notional bps, additional selection buffer


def config():
    return replace(base_config(), position_limit=base_config().trial.quantity)


def candidates(frame):
    if not frame.ready:
        return ()
    ranks = [('touch', 0)]
    if len(frame.bids) > 1:
        ranks.append(('second', 1))
    deep = next((i for i, (p, _) in enumerate(frame.bids)
                 if (frame.midpoint2-2*p)*10000 >= frame.midpoint2), None)
    if deep is not None and deep >= 2:
        ranks.append(('discount_1bps', deep))
    return tuple(ranks)


class SingleCycle:
    """Exactly one entry attempt; exit uses the existing fee-aware FIFO policy."""
    def __init__(self, price):
        self.price = price
        self.sent_at = None
        self.exit = CyclePolicy(1, exit_margin_bps=1)

    def __call__(self, depth, frame, account, cfg, age_ns):
        if self.sent_at is None:
            self.sent_at = depth.timestamp_ns
            return (OrderIntent(Side.BUY, self.price, cfg.trial.quantity),)
        if not account.position or depth.timestamp_ns <= self.sent_at+cfg.trial.ttl_ns+cfg.trial.cancel_ns:
            return ()
        return self.exit(depth, None, account, cfg, age_ns)


def labels(stream, start, end, cfg=None):
    cfg = cfg or config()
    if (end-start) % BLOCK or end <= start:
        raise ValueError('whole cycle blocks required')
    signals = Signals()
    blocks = []
    current = start
    active = []
    sampled = False

    def finish():
        rows = []
        for name, ts, price, x, portfolio in active:
            result = portfolio.finish()
            rows.append({'action': name, 'ts': ts, 'price': price,
                         'quantity': cfg.trial.quantity, 'x': list(x), 'result': result})
        blocks.append({'start': current, 'rows': rows})

    for event in stream:
        ts = event.timestamp_ns
        if not start <= ts < end:
            raise ValueError('event outside cycle hour')
        while ts >= current+BLOCK:
            finish()
            current += BLOCK
            active = []
            sampled = False
        frame = signals.push(event)
        if (not sampled and frame is not None and frame.ready
                and current+5*NS <= ts < current+10*NS):
            sampled = True
            for name, rank in candidates(frame):
                price = frame.bids[rank][0]
                p = Portfolio(name, current, current+BLOCK, cfg=cfg, policy=SingleCycle(price))
                active.append((name, ts, price, frame.quote_vector(Side.BUY,rank,cfg.trial.quantity),p))
        for _, _, _, _, p in active:
            p.event(event)
    while current < end:
        finish()
        current += BLOCK
        active = []
    validate(blocks, start, end, cfg)
    return blocks


def safe(r):
    return r['liquidated_units'] is not None and r['halt'] is None and r['remaining_liquidation_atoms']==0


def target(row):
    """Return per offered notional in bps; no-fill is zero; missing is not zero."""
    r = row['result']
    return r['liquidated_units']/(row['price']*row['quantity']) if safe(r) else None


def validate(blocks, start, end, cfg=None):
    cfg=cfg or config()
    if [b['start'] for b in blocks] != list(range(start,end,BLOCK)):
        raise ValueError('cycle block coverage mismatch')
    for b in blocks:
        rows=b['rows']; names=[r['action'] for r in rows]
        if len(names)!=len(set(names)) or set(names)-set(ACTIONS) or (names and names[0]!='touch'):
            raise ValueError('invalid cycle action set')
        if len({r['ts'] for r in rows})>1:
            raise ValueError('nonmatched decisions')
        for row in rows:
            r=row['result']; q=row['quantity']; p=row['price']; ts=row['ts']
            if (type(q) is not int or q!=cfg.trial.quantity or type(p) is not int or p<=0
                or type(ts) is not int or not b['start']+5*NS<=ts<b['start']+10*NS
                or len(row['x'])!=len(FEATURE_NAMES) or not all(isfinite(x) for x in row['x'])):
                raise ValueError('invalid cycle label identity')
            if r['strategy']!=row['action'] or not 0<=r['sell_atoms']<=r['buy_atoms']<=q or r['buy_atoms']-r['sell_atoms']!=r['terminal_position_atoms'] or r['paired_atoms']!=r['sell_atoms']:
                raise ValueError('cycle inventory mismatch')
            if r['marked_units']!=r['realized_gross_units']+r['unrealized_units']-r['maker_fee_units']:
                raise ValueError('cycle accounting mismatch')
            if not r['buy_atoms'] and (r['liquidated_units'] not in (0,None) or r['maker_fee_units'] or r['counts'].get('fills',0)):
                raise ValueError('nonzero no-fill result')
            if safe(r) and not r['terminal_position_atoms'] and r['liquidated_units']!=r['marked_units']:
                raise ValueError('flat liquidation mismatch')


@dataclass(frozen=True, slots=True)
class CycleModel:
    indices: tuple
    means: tuple
    scales: tuple
    coefficients: tuple
    attempts: int
    fills: int

    def transform(self,x):
        return (1.,*(max(-5.,min(5.,(x[i]-m)/s)) for i,m,s in zip(self.indices,self.means,self.scales)))

    def predict(self,x):
        if any(abs((x[i]-m)/s)>5 for i,m,s in zip(self.indices,self.means,self.scales)):
            return None
        return dot(self.transform(x),self.coefficients)


def fit(blocks, indices):
    rows=[r for b in blocks for r in b['rows'] if target(r) is not None]
    fills=sum(r['result']['buy_atoms']>0 for r in rows)
    if fills<30 or len(rows)-fills<30:
        return None
    means=tuple(sum(r['x'][i] for r in rows)/len(rows) for i in indices)
    scales=tuple(max(1e-9,sqrt(sum((r['x'][i]-m)**2 for r in rows)/len(rows))) for i,m in zip(indices,means))
    model=CycleModel(indices,means,scales,(),len(rows),fills)
    coef=ridge([model.transform(r['x']) for r in rows],[target(r) for r in rows],[1.]*len(rows),penalty=.1)
    return replace(model,coefficients=coef)


def choose(rows, model):
    """Only feature values and action IDs determine the selected quote."""
    if model is None:
        return None
    scores=[(model.predict(r['x']),-ACTIONS.index(r['action']),r['action']) for r in rows]
    viable=[x for x in scores if x[0] is not None and x[0]>MARGIN]
    return max(viable)[2] if viable else None


def metrics(blocks, selector):
    selected=[]
    for b in blocks:
        name=selector(b['rows'])
        if name is not None:
            selected.append(next(r for r in b['rows'] if r['action']==name))
    results=[r['result'] for r in selected]
    complete=all(safe(r) for r in results)
    return {'blocks':len(blocks),'selected':len(results), 'total':sum(r['liquidated_units'] for r in results) if complete else None,
            'paired':sum(r['paired_atoms'] for r in results),'fills':sum(r['counts'].get('fills',0) for r in results),
            'paired_bound':sum(r['realized_gross_units']-r['maker_fee_units'] for r in results), 'safe':complete,
            'unsafe':sum(not safe(r) for r in results), 'ambiguous_orders':sum(r['ambiguous_orders'] for r in results)}


def assess(days):
    if set(days)!=set(DAYS): raise ValueError('invalid cycle dates')
    models={n:fit(days[DAYS[0]],ix) for n,ix in MODELS.items()}
    selectors={'no_trade':lambda rows:None}
    for action in ACTIONS:
        selectors[action]=lambda rows,a=action: a if any(r['action']==a for r in rows) else None
    for name,model in models.items():
        selectors[name]=lambda rows,m=model:choose(rows,m)
    outcomes={n:{d:metrics(days[d],sel) for d in DAYS[1:]} for n,sel in selectors.items()}
    quality={}
    for d,blocks in days.items():
        rows=[r for b in blocks for r in b['rows']]
        missing=sum(not b['rows'] for b in blocks)
        invalid=sum(target(r) is None for r in rows)
        quality[d]={'blocks':len(blocks),'missing_blocks':missing,'actions':len(rows),'unsafe_actions':invalid,
                    'acceptable':len(blocks)>=18*30 and 100*missing<=len(blocks) and bool(rows) and 100*invalid<=len(rows)}
    full=list(outcomes['continuous'].values())
    total=lambda name: sum(m['total'] for m in outcomes[name].values()) if all(m['total'] is not None for m in outcomes[name].values()) else None
    t=total('continuous')
    gates={'model_support':all(m is not None for m in models.values()), 'quality':all(v['acceptable'] for v in quality.values()),
           'positive_both_days':all(m['total'] is not None and m['total']>0 for m in full),
           'paired_every_day':all(m['paired']>0 for m in full),'at_least_100_fills':sum(m['fills'] for m in full)>=100,
           'at_least_0_01_btc_paired':sum(m['paired'] for m in full)>=1_000_000,'positive_paired_bound':sum(m['paired_bound'] for m in full)>0,
           'safe':all(m['safe'] for m in full),'beats_matched_baselines':t is not None and all(total(n) is not None and t>total(n) for n in selectors if n!='continuous')}
    return models,quality,outcomes,gates,all(gates.values())
