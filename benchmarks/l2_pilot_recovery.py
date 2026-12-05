"""Resume strict calibration with bounded, disclosed, data-quality-only pilot replacements."""
import argparse, json, sys, time
from dataclasses import asdict
from l2_multiday import ROOT, key_for, code_hash, hour, atomic, cache_size
from l2_checkpoint_probe import acquire
from aegis_mm.l2_ingest import TRADE_COLUMNS, audit_trades
from aegis_mm.l2_multiday import plan, aggregate, pack_cells
from aegis_mm.l2_pilot_recovery import recover_slot
from aegis_mm.quote_ev import Config, QuoteEV, NS


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--max-mib',type=int,default=1024)
    p.add_argument('--accept-personal-research-terms',action='store_true')
    a=p.parse_args()
    if not a.accept_personal_research_terms or not 1<=a.max_mib<=8192:
        p.error('accept personal research terms and use 1–8192 MiB cap')
    import pyarrow as pa
    import pyarrow.parquet as pq
    if pa.__version__!='21.0.0': raise ValueError('pinned decoder required')
    root=ROOT/'data'/'raw'/'crypto_l2'; root.mkdir(parents=True,exist_ok=True)
    manifest=root/'manifest.json'
    records=json.loads(manifest.read_text(encoding='utf-8')) if manifest.exists() else {}
    cfg=Config(); signature=code_hash(); cap=a.max_mib*1024**2; t=time.monotonic()
    progress={'scope':'calibration pilot only; strict data-quality replacement; no development or holdout',
              'policy':'original hour, then +1h, then +2h; only confirmed trade integrity failure permits replacement',
              'status':'in_progress','attempts':[]}
    audit_path=root/'pilot_recovery_audit.json'
    def record(item):
        progress['attempts'].append(item); atomic(audit_path,progress)
        print(json.dumps(item,allow_nan=False),flush=True)
    def load(dt): return hour(dt,root,records,cap,signature,cfg,pq)
    def diagnose(dt):
        key=key_for(dt,'trades'); path=acquire(root,key,records,cap)
        pf=pq.ParquetFile(path)
        try:
            start=int(dt.timestamp())*NS
            rows=(row for batch in pf.iter_batches(batch_size=16384,columns=list(TRADE_COLUMNS),use_threads=False) for row in batch.to_pylist())
            audit=audit_trades(rows,start,start+3600*NS)
            if audit['rows']!=pf.metadata.num_rows: raise ValueError('diagnostic row count mismatch')
            return audit
        finally: pf.close()
    completed=[]; receipts=[]
    try:
        for slot in plan('pilot'):
            dt,(cells,r,cached)=recover_slot(slot,load,diagnose,record)
            completed.append((dt,cells)); receipts.append(r['identity'])
            print(f'{dt.isoformat()} PASS {"cached" if cached else "replayed"}; {r["counts"]["attempts"]} attempts',flush=True)
        cells,priors,days=aggregate(completed); model=QuoteEV(cells,priors)
        estimates={}; positive=[]
        for k in sorted(cells):
            e=model.estimate(k)
            if e is None: continue
            name='|'.join(map(str,k)); support_days=sum(k in d and d[k].fill_attempts>0 for d in days.values())
            estimates[name]={**asdict(e),'days_with_fills':support_days}
            if e.ev_bps>.1: positive.append(name)
        report={'scope':'local calibration-only pilot with disclosed data-quality replacements; independent hourly resets; not portfolio PnL',
                'calibration_scope':'pilot_recovered','hours':len(completed),'days':len(days),'config':asdict(cfg),
                'code_sha256':signature,'receipts':receipts,'cells':pack_cells(cells),
                'side_rank':{'|'.join(map(str,k)):s.report() for k,s in sorted(priors.items())},
                'day_cells':{d:pack_cells(c) for d,c in days.items()},'supported_estimates':estimates,
                'positive_supported_cells':len(positive),'positive_cells':positive,'selection_audit':progress['attempts'],
                'cache_bytes':cache_size(root),'seconds':time.monotonic()-t}
        dest=root/'queue_ev_calibration_pilot_recovered.json'; atomic(dest,report)
        progress['status']='completed'; atomic(audit_path,progress)
        print(json.dumps({k:v for k,v in report.items() if k not in ('receipts','cells','day_cells','supported_estimates','positive_cells','selection_audit')},indent=2,allow_nan=False))
        print('Supported cells:',len(estimates)); print('Local report:',dest)
        print('PASS: recovered calibration pilot only; profitability not established')
        return 0
    except Exception as exc:
        progress.update(status='blocked',error=f'{type(exc).__name__}: {exc}'); atomic(audit_path,progress)
        print('BLOCKED:',progress['error']); print('Local audit:',audit_path)
        return 1

if __name__=='__main__': sys.exit(main())
