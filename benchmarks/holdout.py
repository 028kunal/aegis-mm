"""Offline paired holdout, feature-weight ablations and fee stress."""
import argparse
import json
from pathlib import Path
import platform
import sys
from time import perf_counter

from aegis_mm.evaluation import (PRIMARY, ABLATIONS, HOLDOUT_SEEDS, STRESS_SEEDS,
    configuration, run_case, summarize, paired_cluster_interval)
from aegis_mm.market_tape import Regime

ROOT=Path(__file__).resolve().parents[1]


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--quick',action='store_true',help='smoke test only, not final evidence')
    p.add_argument('--output',type=Path)
    a=p.parse_args()
    output=a.output or ROOT/'results'/('holdout_quick.json' if a.quick else 'holdout.json')
    if a.quick and output.resolve()==(ROOT/'results'/'holdout.json').resolve(): p.error('quick mode cannot overwrite full evidence')
    seeds=HOLDOUT_SEEDS[:2] if a.quick else HOLDOUT_SEEDS
    stress_seeds=STRESS_SEEDS[:2] if a.quick else STRESS_SEEDS
    steps=60 if a.quick else 400
    start=perf_counter()
    primary=[]; ablations=[]; stress=[]
    for regime in Regime:
        for seed in seeds:
            for name in PRIMARY:
                primary.append(run_case(seed,regime,steps,name))
        print('Primary complete:',regime.value,flush=True)
    # Weight ablations only; these do not disable every use of the signal.
    for regime in (Regime.TOXIC,Regime.TREND_UP,Regime.TREND_DOWN,Regime.VOLATILE,Regime.MIXED):
        for seed in seeds:
            for name in ABLATIONS:
                ablations.append(run_case(seed,regime,steps,name))
        print('Ablations complete:',regime.value,flush=True)
    for fee in (1,3):
        for regime in (Regime.NORMAL,Regime.TOXIC,Regime.MIXED):
            for seed in stress_seeds:
                for name in PRIMARY:
                    stress.append(run_case(seed,regime,steps,name,fee,37,15000))
        print('Fee stress complete:',fee,'bps',flush=True)
    summaries={name:summarize([r for r in primary if r['strategy']==name]) for name in PRIMARY}
    paired=[paired_cluster_interval(primary,'aegis_cost',name) for name in PRIMARY if name!='aegis_cost']
    ablation_pairs=[]
    for name in ABLATIONS:
        target=[r for r in ablations if r['strategy']==name]
        regimes={r['regime'] for r in target}
        control=[r for r in primary if r['strategy']=='aegis_cost' and r['regime'] in regimes]
        ablation_pairs.append(paired_cluster_interval(control+target,'aegis_cost',name))
    by_regime={regime.value:{name:summarize([r for r in primary if r['strategy']==name and r['regime']==regime.value]) for name in PRIMARY} for regime in Regime}
    stress_summary={str(fee):{name:summarize([r for r in stress if r['strategy']==name and r['maker_bps']==fee]) for name in PRIMARY} for fee in (1,3)}
    report={'classification':'smoke test only' if a.quick else 'frozen synthetic holdout and disjoint stress seeds',
            'limitations':'Same generator family as development; no real-market profitability claim. Equal regime weights. Bootstrap intervals are descriptive and do not account for model selection. Weight ablations are partial. Final inventory marked, not liquidated.',
            'units':'tick-lots, not dollars','environment':{'python':sys.version,'platform':platform.platform(),'processor':platform.processor()},
            'configuration':configuration(),'steps_per_run':steps,'summary':summaries,'by_regime':by_regime,
            'paired_comparisons':paired,'ablation_comparisons':ablation_pairs,'fee_stress_summary':stress_summary,
            'primary_runs':primary,'ablation_runs':ablations,'fee_stress_runs':stress,'elapsed_seconds':perf_counter()-start}
    output.parent.mkdir(parents=True,exist_ok=True)
    tmp=output.with_suffix('.tmp'); tmp.write_text(json.dumps(report,indent=2,allow_nan=False)+'\n',encoding='utf-8'); tmp.replace(output)
    print('\nStrategy | Mean PnL | Mean DD | Positive runs | Mean volume | Quote participation | Halts')
    for name,s in summaries.items():
        print(f'{name:16} {s["mean_pnl"]:10.2f} {s["mean_drawdown"]:10.2f} {s["positive_runs"]:3}/{s["runs"]:<3} {s["mean_volume"]:9.1f} {s["quote_participation"]:7.1%} {s["halts"]:3}')
    print('Paired intervals:',json.dumps(paired))
    print('Ablation intervals:',json.dumps(ablation_pairs))
    for fee, group in stress_summary.items():
        print('Fee stress',fee,'bps:', ', '.join(f'{name}={v["mean_pnl"]:.2f}' for name,v in group.items()))
    print(f'Completed {len(primary)+len(ablations)+len(stress)} runs in {report["elapsed_seconds"]:.2f}s; report: {output}')

if __name__=='__main__': main()
