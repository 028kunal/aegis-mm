"""Offline 1x/10x workload profiling and post-selection confirmation."""
import argparse
import json
import os
import platform
import sys
from pathlib import Path
from aegis_mm.profiling import scale_case, CONFIRMATION_SEEDS
from aegis_mm.evaluation import run_case, summarize, paired_cluster_interval
from aegis_mm.market_tape import Regime

ROOT=Path(__file__).resolve().parents[1]

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--quick',action='store_true',help='smoke only')
    a=p.parse_args()
    size=40 if a.quick else 400
    cases=[]
    for steps in (size,size*10):
        case=scale_case(steps,1 if a.quick else 3)
        cases.append(case)
        print(f'{steps} steps: {case["median_seconds"]:.4f}s, {case["steps_per_second"]:.0f} steps/s, peak {case["peak_traced_bytes"]/1048576:.3f} MiB',flush=True)
        print('Decision latency:',json.dumps(case['decision_latency']),flush=True)
        print('Top self-time functions:',json.dumps(case['hotspots'][:3]),flush=True)
    small,large=cases
    rows=[]; variants=('fixed','inventory','cost_fixed','cost_inventory','aegis_cost')
    seeds=CONFIRMATION_SEEDS[:2] if a.quick else CONFIRMATION_SEEDS
    for regime in Regime:
        for seed in seeds:
            for strategy in variants:
                rows.append(run_case(seed,regime,40 if a.quick else 400,strategy,1,53,12500))
        print('Confirmation complete:',regime.value,flush=True)
    summary={n:summarize([r for r in rows if r['strategy']==n]) for n in variants}
    paired=[paired_cluster_interval(rows,'aegis_cost',n) for n in variants if n!='aegis_cost']
    ratios={'workload':10,'time':large['median_seconds']/small['median_seconds'],'peak_traced_memory':large['peak_traced_bytes']/small['peak_traced_bytes'],'throughput':large['steps_per_second']/small['steps_per_second']}
    report={'classification':'smoke only' if a.quick else 'offline performance and post-selection synthetic confirmation','environment':{'python':sys.version,'platform':platform.platform(),'processor':platform.processor(),'logical_cpus':os.cpu_count()},'scale_cases':cases,'ratios':ratios,'confirmation_seeds':seeds,'confirmation_summary':summary,'confirmation_paired':paired,'confirmation_runs':rows,'limitations':'Single-instrument serial simulation, not live exchange throughput. Decision timings exclude matching and risk, and include timer overhead. Tracemalloc peak is Python allocation memory, not process RSS. Profile timings are instrumented and separate. Same generator family; four confirmation seed clusters, not proof of real-world profitability. Mark-to-market without terminal liquidation.'}
    output=ROOT/'results'/('performance_quick.json' if a.quick else 'performance.json'); output.parent.mkdir(exist_ok=True)
    tmp=output.with_suffix('.tmp'); tmp.write_text(json.dumps(report,indent=2,allow_nan=False)+'\n',encoding='utf-8'); tmp.replace(output)
    print('Scale ratios:',json.dumps(ratios)); print('Confirmation summary:',json.dumps(summary)); print('Paired intervals:',json.dumps(paired)); print('Report:',output)

if __name__=='__main__': main()
