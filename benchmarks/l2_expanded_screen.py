"""Resumable fixed full calibration portfolio screen. Local personal research only."""
import argparse, hashlib, json, sys, time
from dataclasses import asdict
from urllib.error import HTTPError
from pathlib import Path
from l2_multiday import ROOT, key_for, atomic, digest
from l2_checkpoint_probe import acquire, cache_size
from l2_portfolio_diagnostic import session, summarize
from aegis_mm.l2_cycle import DEPTH_LEVELS, NAMES, POLICIES, config
from aegis_mm.l2_multiday import plan
from aegis_mm.l2_expanded import DATA_ERRORS, MIN_HOURS_PER_DAY, assess, check_session
from aegis_mm.l2_ingest import BOOK_COLUMNS, TRADE_COLUMNS
from aegis_mm.l2_portfolio import USD_UNITS


def signature():
    # Include the replay, ledger, domain and parser, not merely the policy file.
    paths=sorted((ROOT/'src'/'aegis_mm').glob('*.py'))+sorted((ROOT/'benchmarks').glob('l2*.py'))
    return hashlib.sha256(''.join(p.name+digest(p) for p in paths).encode()).hexdigest()


def payload_hash(value):
    return hashlib.sha256(json.dumps(value,sort_keys=True,separators=(',',':'),allow_nan=False).encode()).hexdigest()


def identity_for(dt,root,records,cap,pq):
    files={}
    for kind,cols in (('orderbook',BOOK_COLUMNS),('trades',TRADE_COLUMNS)):
        key=key_for(dt,kind); path=acquire(root,key,records,cap)
        if path.stat().st_size>512*1024**2: raise ValueError('archive exceeds per-file cap')
        pf=pq.ParquetFile(path)
        try:
            if not 0<pf.metadata.num_rows<=10_000_000 or set(cols)-set(pf.schema_arrow.names): raise ValueError('archive schema/count mismatch')
            files[kind]={'key':key,'rows':pf.metadata.num_rows,'sha256':records[key]['sha256']}
        finally: pf.close()
    return {'hour_utc':dt.isoformat(),'files':files}


def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--max-mib',type=int,default=4096);p.add_argument('--accept-personal-research-terms',action='store_true');a=p.parse_args()
    if not a.accept_personal_research_terms or not 1<=a.max_mib<=4096:p.error('accept personal research terms and use a 1–4096 MiB cap')
    import pyarrow as pa
    import pyarrow.parquet as pq
    if pa.__version__!='21.0.0':raise ValueError('pinned decoder required')
    root=ROOT/'data'/'raw'/'crypto_l2';root.mkdir(parents=True,exist_ok=True)
    manifest=root/'manifest.json';records=json.loads(manifest.read_text(encoding='utf-8')) if manifest.exists() else {}
    cfg=config();cap=a.max_mib*1024**2;started=time.monotonic(); sessions=[];excluded=[]
    experiment={'schema':1,'code_sha256':signature(),'decoder':pa.__version__,'config':asdict(cfg),'depth_levels':DEPTH_LEVELS,'policies':{n:asdict(v) for n,v in POLICIES.items()},'names':list(NAMES),'hours':[d.isoformat() for d in plan('full')],'coverage_floor':MIN_HOURS_PER_DAY}
    receipt_dir=root/'expanded_cycle_receipts'/payload_hash(experiment)
    progress=root/'expanded_cycle_progress.json'
    def save(status,error=None):
        atomic(progress,{'status':status,'experiment':experiment,'accepted_hours':[s['hour'] for s in sessions],'excluded':excluded,'error':error})
    try:
        for i,dt in enumerate(plan('full'),1):
            h=dt.isoformat(); receipt=receipt_dir/f'{dt:%Y-%m-%d_%H}.json'
            try:
                identity=identity_for(dt,root,records,cap,pq)
            except HTTPError as exc:
                if exc.code!=404: raise
                excluded.append({'hour':h,'reason':'http_404'});save('in_progress');print(f'[{i}/72] {h} EXCLUDED archive unavailable',flush=True);continue
            try:
                if receipt.exists():
                    old=json.loads(receipt.read_text(encoding='utf-8'))
                    if old['identity']!=identity or old['experiment']!=experiment or old['result_sha256']!=payload_hash(old['result']):raise ValueError('cached portfolio receipt mismatch')
                    r=old['result'];cached=True
                else:
                    r=session(root,dt,identity,None,pq,cfg,names=NAMES,policies=POLICIES,levels=DEPTH_LEVELS);cached=False
                check_session(r,dt)
            except ValueError as exc:
                if str(exc) not in DATA_ERRORS: raise
                excluded.append({'hour':h,'reason':str(exc),'identity':identity});save('in_progress');print(f'[{i}/72] {h} EXCLUDED {exc}',flush=True);continue
            if not cached: atomic(receipt,{'identity':identity,'experiment':experiment,'result':r,'result_sha256':payload_hash(r)})
            sessions.append(r);save('in_progress')
            print(f'[{i}/72] {h} PASS '+('cached' if cached else 'replayed')+' '+json.dumps({x['strategy']:None if x['liquidated_units'] is None else round(x['liquidated_units']/USD_UNITS,8) for x in r['results']}),flush=True)
        coverage,checks,nomination=assess(sessions,excluded)
        summary=summarize(sessions,NAMES) if sessions else {}
        result={'scope':'local expanded in-sample calibration only; independent hourly cash resets; all 72 planned slots accounted for; no development or holdout; no sustained profitability claim','experiment':experiment,'coverage':coverage,'excluded':excluded,'sessions':sessions,'summary':summary,'selection_checks':checks,'calibration_nomination':nomination,'cache_bytes':cache_size(root),'seconds':time.monotonic()-started}
        dest=root/'expanded_cycle_calibration_screen.json';atomic(dest,result);save('completed')
        print('Coverage:',json.dumps(coverage));print('Excluded:',json.dumps([{k:v for k,v in e.items() if k!='identity'} for e in excluded]));print(json.dumps(summary,indent=2,allow_nan=False))
        print('Candidate gates:',json.dumps({n:{**v,'liquidated_net_usdt':None if v['liquidated_net_units'] is None else v['liquidated_net_units']/USD_UNITS} for n,v in checks.items()},indent=2,allow_nan=False))
        print('Calibration nomination:',nomination or 'NONE');print('Local report:',dest);print('PASS: calibration experiment completed; not independent evidence')
        return 0
    except Exception as exc:
        save('blocked',f'{type(exc).__name__}: {exc}');print('BLOCKED:',type(exc).__name__,str(exc));print('Local progress:',progress);return 1

if __name__=='__main__':sys.exit(main())
