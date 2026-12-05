"""Predetermined passive-cycle calibration policies, not a live trading system.
All quotes use actual visible depth levels and exact integer price/fee comparisons.
Entry discounts are relative to observed midpoint; exit targets use FIFO basis.
"""
from dataclasses import dataclass, replace
from collections import defaultdict
from .domain import Side, OrderIntent
from .quote_ev import NS, Config
from .l2_portfolio import PortfolioConfig, USD_UNITS

# Frozen before examining these portfolio diagnostics. No holdout access here.
DEPTH_LEVELS=100
BASELINES=('no_trade','fixed_bbo','inventory_rank','passive_cycle')
@dataclass(frozen=True,slots=True)
class CyclePolicy:
    discount_bps:int
    exit_margin_bps:int=1
    def __post_init__(self):
        if type(self.discount_bps) is not int or self.discount_bps<=0 or type(self.exit_margin_bps) is not int or self.exit_margin_bps<0:
            raise ValueError('invalid cycle parameters')
    @property
    def name(self): return f'cycle_discount_{self.discount_bps}bps'
    def __call__(self,depth,features,account,cfg,age_ns):
        q=cfg.trial.quantity; fee=cfg.trial.maker_bps
        if account.position==0:
            mid2=depth.bids[0][0]+depth.asks[0][0]
            price=next((p for p,_ in depth.bids if (mid2-2*p)*10000>=mid2*self.discount_bps),None)
            return () if price is None else (OrderIntent(Side.BUY,price,q),)
        qty=min(q,account.position)
        if age_ns>=cfg.exit_after_ns:
            return (OrderIntent(Side.SELL,depth.asks[0][0],qty),)
        remaining=qty; basis=0
        for lot in account.lots:
            if lot.signed_quantity<=0: raise ValueError('not long-only inventory')
            n=min(remaining,lot.signed_quantity); basis+=n*lot.entry_ticks; remaining-=n
            if not remaining: break
        if remaining: raise ValueError('missing FIFO entry basis')
        price=next((p for p,_ in depth.asks if p*qty*(10000-fee)>=basis*(10000+fee+self.exit_margin_bps)),None)
        return () if price is None else (OrderIntent(Side.SELL,price,qty),)

POLICIES={p.name:p for p in (CyclePolicy(1),CyclePolicy(2),CyclePolicy(3))}
NAMES=BASELINES+tuple(POLICIES)

def config():
    # The standalone trial interval is unused in portfolio replay but must meet Config's contract.
    return replace(PortfolioConfig(),trial=replace(Config(),ttl_ns=5*NS,interval_ns=20*NS),drain_ns=10*NS)


def assess(sessions):
    """Screen on calibration only. All three dates and all nine hours are required.
    A positive result is a nomination for later development, never independent evidence.
    """
    if len(sessions)!=9 or len({s['hour'] for s in sessions})!=9: raise ValueError('nine unique calibration hours required')
    expected={'2026-11-01','2026-11-02','2026-11-03'}
    days=[s['hour'][:10] for s in sessions]
    if set(days)!=expected or any(days.count(d)!=3 for d in expected): raise ValueError('invalid calibration dates')
    for s in sessions:
        if len(s['results'])!=len(NAMES) or set(r['strategy'] for r in s['results'])!=set(NAMES): raise ValueError('incomplete matched strategy set')
        n=next(r for r in s['results'] if r['strategy']=='no_trade')
        if n['liquidated_units']!=0 or n['paired_atoms']!=0 or n['maker_fee_units']!=0: raise ValueError('invalid no-trade baseline')
    evaluations={}
    for name in POLICIES:
        by_day=defaultdict(list)
        for s,d in zip(sessions,days): by_day[d].append(next(r for r in s['results'] if r['strategy']==name))
        rows=[r for rr in by_day.values() for r in rr]
        complete=all(r['liquidated_units'] is not None for r in rows)
        daily={d:(sum(r['liquidated_units'] for r in rr) if all(r['liquidated_units'] is not None for r in rr) else None) for d,rr in sorted(by_day.items())}
        total=sum(r['liquidated_units'] for r in rows) if complete else None
        paired=sum(r['paired_atoms'] for r in rows)
        fills=sum(r['counts'].get('fills',0) for r in rows)
        # This deliberately subtracts ALL maker fees, including unpaired inventory fees.
        # It is a conservative bound on paired trading PnL, not exact fee attribution.
        paired_bound=sum(r['realized_gross_units']-r['maker_fee_units'] for r in rows)
        checks={'positive_liquidated_net':total is not None and total>0,
                'positive_at_least_two_days':sum(v is not None and v>0 for v in daily.values())>=2,
                'paired_every_day':all(sum(r['paired_atoms'] for r in rr)>0 for rr in by_day.values()),
                'at_least_100_fill_events':fills>=100,
                'at_least_0_01_btc_paired':paired>=1_000_000,
                'positive_conservative_paired_net':paired_bound>0,
                'no_halts_or_incomplete_liquidations':complete and not any(r['halt'] is not None for r in rows)}
        evaluations[name]={'checks':checks,'eligible':all(checks.values()),'liquidated_net_units':total,'daily_net_units':daily,
                           'paired_net_lower_bound_units':paired_bound,'paired_atoms':paired,'fill_events':fills,
                           'flat_decisions':sum(r['counts'].get('flat_decisions',0) for r in rows),
                           'flat_no_proposal':sum(r['counts'].get('flat_no_proposal',0) for r in rows)}
    eligible=[n for n,v in evaluations.items() if v['eligible']]
    # Deterministic tie break; no-trade is not represented as a profitable candidate.
    selected=max(eligible,key=lambda n:(evaluations[n]['liquidated_net_units'],n)) if eligible else None
    return evaluations,selected
