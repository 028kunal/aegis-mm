"""Paired new synthetic experiment and optional historical diagnostics; frozen policy."""
import argparse,json,platform,sys
from dataclasses import asdict,replace
from pathlib import Path
from time import perf_counter
from aegis_mm.online import OnlineAdaptive
from aegis_mm.cost_aware import CostPolicy,AegisCostAware
from aegis_mm.strategy import StrategyConfig
from aegis_mm.evaluation import summarize, paired_cluster_interval
from aegis_mm.market_tape import Regime,TapeConfig
from aegis_mm.simulator import Simulator,SimulationConfig
from aegis_mm.ledger import MONEY_SCALE,FeeSchedule
from aegis_mm.historical import ReplayConfig
from aegis_mm.edge_replay import replay_timed
from aegis_mm.matched import matched_config,matched_factory
from edge_replay import ROOT,SYMBOLS,PREFIX,EXPECTED,load
SEEDS=(14009,14011,14029,14033)
NAMES=('aegis_cost','online_adaptive')

def make(name,fee,small=False):
    cfg=StrategyConfig(position_limit=10,size=2,max_order_size=2) if small else StrategyConfig()
    p=CostPolicy(maker_bps=fee,allow_reducing_exception=not small)
    return (OnlineAdaptive if name=='online_adaptive' else AegisCostAware)(p,cfg)

def synthetic(seeds,steps):
    rows=[]
    for fee in (1,3):
        for regime in Regime:
            for seed in seeds:
                c=SimulationConfig(TapeConfig(steps,seed,regime,12000,83),fees=FeeSchedule(fee,1))
                for name in NAMES:
                    t=perf_counter(); r=Simulator(c).run(make(name,fee)); elapsed=perf_counter()-t
                    maxpos=max(abs(x.position) for x in r.records)
                    if maxpos>c.position_limit: raise AssertionError('position breach')
                    rows.append(dict(seed=seed,regime=regime.value,steps=steps,strategy=name,maker_bps=fee,regime_length=83,initial_reference=12000,pnl=r.final_pnl_units/MONEY_SCALE,drawdown=r.max_drawdown_units/MONEY_SCALE,volume=r.total_agent_volume,quote_steps=sum(x.quoted_orders>0 for x in r.records),fees=r.fees_units/MONEY_SCALE,markout=r.total_agent_markout_units/MONEY_SCALE,informed_volume=r.total_informed_agent_volume,max_position=maxpos,halt=r.halt_reason,final_position=r.final_position,elapsed_seconds=elapsed))
            print(f'Synthetic {fee} bps {regime.value} complete',flush=True)
    return rows

def historical():
    rows=[]; c=matched_config(ReplayConfig())
    for symbol in SYMBOLS:
        events=load(symbol)
        for window,chunk in [('development',events[:PREFIX]),('reused_suffix',events[PREFIX:])]:
            tape=tuple(replace(e,market=replace(e.market,sequence=i)) for i,e in enumerate(chunk))
            for name in ('small_adaptive','selective_edge','online_adaptive'):
                s=make(name,c.fees.maker_bps,True) if name=='online_adaptive' else matched_factory(name,c.fees.maker_bps,c.risk.max_price_distance_ticks)
                r=replay_timed(tape,s,c); f=r.financial; a=r.terminal; scale=MONEY_SCALE*100
                row=dict(symbol=symbol,window=window,strategy=name,archive_sha256=EXPECTED[symbol],**asdict(r),net_usd=f.pnl_units/scale,realized_gross_usd=a.realized_gross_units/scale,flat_estimate_usd=None if a.flat_pnl_estimate_units is None else a.flat_pnl_estimate_units/scale,net_per_share=f.pnl_units/scale/f.volume if f.volume else None)
                rows.append(row); print(f'{symbol} {window} {name} net={row["net_usd"]:.2f} volume={f.volume} paired={a.closed_pairs} realized_gross={row["realized_gross_usd"]:.2f} flat={row["flat_estimate_usd"]}',flush=True)
    return rows

def main():
    p=argparse.ArgumentParser(description=__doc__); p.add_argument('--historical',action='store_true'); p.add_argument('--smoke',action='store_true'); a=p.parse_args()
    rows=synthetic(SEEDS[:2] if a.smoke else SEEDS,80 if a.smoke else 400)
    summaries={str(fee):{n:summarize([r for r in rows if r['maker_bps']==fee and r['strategy']==n]) for n in NAMES} for fee in (1,3)}
    intervals={str(fee):paired_cluster_interval([r for r in rows if r['maker_bps']==fee],NAMES[1],NAMES[0]) for fee in (1,3)}
    print(json.dumps(summaries,indent=2)); print('Paired differences:',json.dumps(intervals))
    report=dict(classification='experimental paired synthetic evaluation; historical windows reused; no live profitability claim',python=sys.version,platform=platform.platform(),smoke=a.smoke,summary=summaries,paired=intervals,synthetic=rows,historical=historical() if a.historical else [])
    output=ROOT/'results'/('online_smoke.json' if a.smoke else 'online_evaluation.json'); output.parent.mkdir(exist_ok=True); tmp=output.with_suffix('.tmp'); tmp.write_text(json.dumps(report,indent=2,allow_nan=False)+'\n',encoding='utf-8'); tmp.replace(output); print('Report:',output)
if __name__=='__main__': main()
