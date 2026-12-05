"""Reproducible scale and latency measurements; no strategy parameter changes."""
import cProfile
import hashlib
import math
import pstats
import tracemalloc
from dataclasses import asdict
from statistics import median
from time import perf_counter_ns
import json

from .evaluation import factory, HOLDOUT_SEEDS, STRESS_SEEDS
from .market_tape import TapeConfig, Regime
from .simulator import Simulator, SimulationConfig
from .ledger import FeeSchedule

CONFIRMATION_SEEDS = (1201, 1213, 1223, 1237)
assert not set(CONFIRMATION_SEEDS) & (set(HOLDOUT_SEEDS) | set(STRESS_SEEDS) | {4, 17, 42})


def percentiles_ns(samples):
    """Nearest-rank percentiles (microseconds), without interpolation."""
    values = sorted(samples)
    if not values or any(type(v) is not int or v < 0 for v in values):
        raise ValueError('nonempty nonnegative integer timings required')
    return {'count': len(values), **{f'p{p}_us': values[math.ceil(len(values)*p/100)-1]/1000 for p in (50,95,99,100)}}


class TimedStrategy:
    def __init__(self, base):
        self.base = base
        self.samples = []
    def quote(self, observation):
        start = perf_counter_ns()
        result = self.base.quote(observation)
        self.samples.append(perf_counter_ns()-start)
        return result


def fingerprint(result):
    """Hash complete economic trace, not merely terminal PnL."""
    return hashlib.sha256(json.dumps(asdict(result), sort_keys=True, separators=(',', ':')).encode()).hexdigest()


def scale_case(steps, repeats=3, seed=2027):
    if type(steps) is not int or steps < 1 or type(repeats) is not int or repeats < 1:
        raise ValueError('positive integer steps and repeats required')
    cfg = SimulationConfig(TapeConfig(steps, seed, Regime.MIXED), fees=FeeSchedule(1,1))
    def run(strategy=None):
        return Simulator(cfg).run(strategy if strategy is not None else factory('aegis_cost',1))
    # Warm-up is separate and not reported.
    Simulator(SimulationConfig(TapeConfig(min(steps,100),seed,Regime.MIXED),fees=FeeSchedule(1,1))).run(factory('aegis_cost',1))
    durations=[]; hashes=[]
    for _ in range(repeats):
        start=perf_counter_ns(); result=run(); durations.append((perf_counter_ns()-start)/1e9)
        hashes.append(fingerprint(result))
    if len(set(hashes)) != 1: raise AssertionError('nondeterministic replay')
    if len(result.records)!=steps or max(abs(r.position) for r in result.records)>cfg.position_limit:
        raise AssertionError('invalid simulation result')
    timed=TimedStrategy(factory('aegis_cost',1)); observed=run(timed)
    if fingerprint(observed)!=hashes[0]: raise AssertionError('timing changed results')
    # Separate allocation run; exclude tracing overhead from throughput and latency.
    if tracemalloc.is_tracing(): raise RuntimeError('tracemalloc already active')
    tracemalloc.start()
    try:
        memory_result=run(); _,peak=tracemalloc.get_traced_memory()
    finally: tracemalloc.stop()
    if fingerprint(memory_result)!=hashes[0]: raise AssertionError('memory instrumentation changed results')
    profiler=cProfile.Profile(); profiled=profiler.runcall(run)
    if fingerprint(profiled)!=hashes[0]: raise AssertionError('profiling changed results')
    stats=pstats.Stats(profiler)
    hotspots=[]
    for (file,line,name),(primitive,total,self_time,cumulative,_) in sorted(stats.stats.items(),key=lambda pair:pair[1][2],reverse=True):
        if '/aegis_mm/' not in file.replace('\\','/'): continue
        hotspots.append({'file':file.replace('\\','/').rsplit('/',1)[-1],'line':line,'function':name,'calls':total,'self_seconds':self_time,'cumulative_seconds':cumulative})
        if len(hotspots)==8: break
    elapsed=median(durations)
    return {'steps':steps,'repeats':repeats,'seed':seed,'maker_bps':1,'elapsed_samples_s':durations,'median_seconds':elapsed,'steps_per_second':steps/elapsed,'decision_latency':percentiles_ns(timed.samples) if timed.samples else None,'peak_traced_bytes':peak,'trace_sha256':hashes[0],'max_abs_position':max(abs(r.position) for r in result.records),'halt_reason':result.halt_reason,'hotspots':hotspots}
