"""Calibration-only matched deep-book passive cycle screen. No download or holdout access."""
import argparse, json, sys, time
from dataclasses import asdict
from l2_multiday import ROOT, atomic
from l2_portfolio_diagnostic import load_calibration,session,summarize
from aegis_mm.l2_cycle import DEPTH_LEVELS,NAMES,POLICIES,config,assess
from aegis_mm.l2_portfolio import USD_UNITS

def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--accept-personal-research-terms',action='store_true');a=p.parse_args()
    if not a.accept_personal_research_terms:p.error('accept personal research terms')
    import pyarrow as pa
    import pyarrow.parquet as pq
    if pa.__version__!='21.0.0':raise ValueError('pinned decoder required')
    root=ROOT/'data'/'raw'/'crypto_l2';selected,_=load_calibration(root);cfg=config();sessions=[];started=time.monotonic()
    for dt,identity in selected:
        r=session(root,dt,identity,None,pq,cfg,names=NAMES,policies=POLICIES,levels=DEPTH_LEVELS);sessions.append(r)
        print(dt.isoformat(),json.dumps({x['strategy']:{'net_usdt':None if x['liquidated_units'] is None else x['liquidated_units']/USD_UNITS,'fills':x['counts'].get('fills',0),'paired_btc':x['paired_atoms']/10**8,'flat_no_proposal':x['counts'].get('flat_no_proposal',0)} for x in r['results']}),flush=True)
    summary=summarize(sessions,NAMES);checks,nomination=assess(sessions)
    dest=root/'passive_cycle_calibration_screen.json'
    atomic(dest,{'scope':'local calibration-only fixed candidate screen; independent hourly cash resets; no development or holdout; not evidence of sustained profitability','depth_levels':DEPTH_LEVELS,'config':asdict(cfg),'policies':{n:asdict(p) for n,p in POLICIES.items()},'sessions':sessions,'summary':summary,'selection_checks':checks,'calibration_nomination':nomination,'seconds':time.monotonic()-started})
    print(json.dumps(summary,indent=2,allow_nan=False))
    print('Candidate gates:',json.dumps({n:{'checks':v['checks'],'net_usdt':None if v['liquidated_net_units'] is None else v['liquidated_net_units']/USD_UNITS,'paired_net_lower_bound_usdt':v['paired_net_lower_bound_units']/USD_UNITS,'flat_decisions':v['flat_decisions'],'flat_no_proposal':v['flat_no_proposal']} for n,v in checks.items()},indent=2,allow_nan=False))
    print('Calibration nomination:',nomination or 'NONE');print('Local report:',dest)
    print('PASS: calibration screen completed; no sustained profitability claim')
    return 0
if __name__=='__main__':sys.exit(main())
