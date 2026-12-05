"""Frozen paired synthetic evaluation; all monetary results are tick-lots."""
from dataclasses import asdict, replace
from random import Random
from statistics import mean
from time import perf_counter

from .cost_aware import AegisCostAware, CostAware, CostPolicy
from .ledger import FeeSchedule, MONEY_SCALE
from .market_tape import Regime, TapeConfig
from .simulator import FixedSpread, SimulationConfig, Simulator
from .strategy import AdaptiveMarketMaker, InventoryAware, StrategyConfig

# Predeclared before running this evaluation. Never tune on these seeds.
HOLDOUT_SEEDS = (101, 137, 211, 307, 401, 503, 601, 701)
STRESS_SEEDS = (811, 907, 1009, 1103)
PRIMARY = ('fixed', 'inventory', 'adaptive', 'cost_fixed', 'cost_inventory', 'aegis_cost')
ABLATIONS = ('no_toxicity_spread', 'no_trend_forecast', 'no_volatility_spread')


def factory(name, fee):
    cfg = StrategyConfig()
    policy = CostPolicy(maker_bps=fee)
    if name == 'fixed': return FixedSpread()
    if name == 'inventory': return InventoryAware(cfg)
    if name == 'adaptive': return AdaptiveMarketMaker(cfg)
    if name == 'cost_fixed': return CostAware(FixedSpread(), policy)
    if name == 'cost_inventory': return CostAware(InventoryAware(cfg), policy)
    if name == 'aegis_cost': return AegisCostAware(policy, cfg)
    changes = {'no_toxicity_spread': {'toxicity_weight': 0},
               'no_trend_forecast': {'trend_weight': 0},
               'no_volatility_spread': {'vol_weight': 0}}
    if name not in changes: raise ValueError('unknown strategy')
    return AegisCostAware(policy, replace(cfg, **changes[name]))


def run_case(seed, regime, steps, name, fee=0, regime_length=100, initial_reference=10000):
    config = SimulationConfig(TapeConfig(steps, seed, regime, initial_reference, regime_length),
                              fees=FeeSchedule(fee, 1))
    t = perf_counter()
    result = Simulator(config).run(factory(name, fee))
    elapsed = perf_counter()-t
    records = result.records
    maxpos = max(abs(r.position) for r in records)
    if maxpos > config.position_limit: raise AssertionError('position violation')
    if len(records) != steps: raise AssertionError('incomplete run')
    return {'seed':seed, 'regime':regime.value, 'steps':steps, 'strategy':name,
            'maker_bps':fee, 'regime_length':regime_length, 'initial_reference':initial_reference,
            'pnl':result.final_pnl_units/MONEY_SCALE,
            'gross_pnl':(result.final_pnl_units+result.fees_units)/MONEY_SCALE,
            'fees':result.fees_units/MONEY_SCALE, 'drawdown':result.max_drawdown_units/MONEY_SCALE,
            'volume':result.total_agent_volume,'informed_volume':result.total_informed_agent_volume,
            'markout':result.total_agent_markout_units/MONEY_SCALE,
            'max_position':maxpos,'final_position':result.final_position,
            'quote_steps':sum(r.quoted_orders>0 for r in records),
            'rejects':result.total_rejected_orders,'halt':result.halt_reason,
            'elapsed_seconds':elapsed}


def summarize(rows):
    if not rows: raise ValueError('empty results')
    return {'runs':len(rows),'mean_pnl':mean(r['pnl'] for r in rows),
            'mean_drawdown':mean(r['drawdown'] for r in rows),
            'positive_runs':sum(r['pnl']>0 for r in rows),
            'worst_pnl':min(r['pnl'] for r in rows),
            'mean_volume':mean(r['volume'] for r in rows),
            'quote_participation':mean(r['quote_steps']/r['steps'] for r in rows),
            'mean_fees':mean(r['fees'] for r in rows),
            'mean_markout':mean(r['markout'] for r in rows),
            'informed_volume_fraction':sum(r['informed_volume'] for r in rows)/max(1,sum(r['volume'] for r in rows)),
            'max_position':max(r['max_position'] for r in rows),
            'halts':sum(r['halt'] is not None for r in rows)}


def paired_cluster_interval(rows, candidate, baseline, draws=2000):
    """Paired difference; bootstrap seed clusters, not correlated event rows."""
    if draws < 1: raise ValueError('draws must be positive')
    def index(name):
        out={}
        for r in rows:
            if r['strategy'] != name: continue
            key=tuple(r[k] for k in ('seed','regime','steps','maker_bps','regime_length','initial_reference'))
            if key in out: raise ValueError('duplicate paired case')
            out[key]=r['pnl']
        return out
    a,b=index(candidate),index(baseline)
    if not a or a.keys()!=b.keys(): raise ValueError('unmatched comparison cases')
    clusters={}
    for k in sorted(a): clusters.setdefault(k[0],[]).append(a[k]-b[k])
    vals=[mean(v) for v in clusters.values()]
    if len(vals)<2: raise ValueError('at least two seed clusters required')
    rng=Random(82731)
    boot=sorted(mean(rng.choices(vals,k=len(vals))) for _ in range(draws))
    return {'candidate':candidate,'baseline':baseline,'seed_clusters':len(vals),
            'pairs':len(a),'mean_paired_pnl_delta':mean(vals),
            'bootstrap_95_interval':[boot[int(.025*(draws-1))],boot[int(.975*(draws-1))]],
            'wins':sum(a[k]>b[k] for k in a),'ties':sum(a[k]==b[k] for k in a)}


def configuration():
    return {'strategy':asdict(StrategyConfig()), 'cost_policy':asdict(CostPolicy()),
            'holdout_seeds':HOLDOUT_SEEDS,'stress_seeds':STRESS_SEEDS,
            'primary':PRIMARY,'ablations':ABLATIONS}
