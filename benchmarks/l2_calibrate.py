"""Local-only calibration smoke test on the previously verified November 1 hour.
No download, no evaluation-day access, no portfolio PnL. Do not publish data-derived output.
"""
import argparse, json, os, sys
from datetime import datetime, timezone
from dataclasses import asdict
from pathlib import Path
from time import monotonic
from l2_acquire import ROOT,digest,VENUE,SYMBOL
from aegis_mm.l2_ingest import BOOK_COLUMNS,TRADE_COLUMNS
from aegis_mm.l2_stream import depths,trades,events
from aegis_mm.quote_ev import Config,QuoteEV,calibrate,NS

START=datetime(2026,11,1,20,tzinfo=timezone.utc)

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--accept-personal-research-terms',action='store_true')
    a=p.parse_args()
    if not a.accept_personal_research_terms: p.error('accept personal research restrictions first')
    import pyarrow.parquet as pq
    root=ROOT/'data'/'raw'/'crypto_l2'; t=monotonic()
    manifest=json.loads((root/'manifest.json').read_text(encoding='utf-8'))
    audit=json.loads((root/'checkpoint_probe_audit.json').read_text(encoding='utf-8'))
    if not audit.get('strict_checkpoint_pass') or audit.get('selected_hour_utc')!=START.isoformat(): raise ValueError('verified probe receipt required for fixed hour')
    files={}; readers={}; counters={}
    try:
        for kind,cols in (('orderbook',BOOK_COLUMNS),('trades',TRADE_COLUMNS)):
            key=f'{VENUE}/{START:%Y-%m-%d/%H}/{SYMBOL}_{kind}.parquet'; path=root/key; item=manifest[key]
            if path.stat().st_size!=item['bytes'] or digest(path)!=item['sha256']: raise ValueError('archive integrity failure')
            if path.stat().st_size>512*1024**2: raise ValueError('file exceeds size cap')
            pf=readers[kind]=pq.ParquetFile(path)
            if pf.metadata.num_rows>10_000_000 or set(cols)-set(pf.schema_arrow.names): raise ValueError('invalid schema or row cap')
            files[kind]={'sha256':item['sha256'],'rows':pf.metadata.num_rows,'key':key}
        def rows(kind,cols):
            count=0
            for batch in readers[kind].iter_batches(batch_size=16384,columns=list(cols),use_threads=False):
                for row in batch.to_pylist(): count+=1; yield row
            counters[kind]=count
        start=int(START.timestamp())*NS; end=start+3600*NS; cfg=Config()
        print('Calibrating verified hour; four independent passive quote trials per sample...',flush=True)
        counts,cells,priors=calibrate(events(depths(rows('orderbook',BOOK_COLUMNS),start,end),trades(rows('trades',TRADE_COLUMNS),start,end)),start,end,cfg)
        if any(counters.get(k)!=v['rows'] for k,v in files.items()): raise ValueError('row count mismatch')
        model=QuoteEV(cells,priors); estimates={}
        for key in sorted(cells):
            estimate=model.estimate(key)
            if estimate is not None: estimates['|'.join(map(str,key))]=asdict(estimate)
        report={'scope':'calibration only; independent counterfactual quote labels, not portfolio or PnL; no holdout access',
                'hour_utc':START.isoformat(),'files':files,'config':asdict(cfg),'counts':counts,
                'side_rank':{'|'.join(map(str,k)):v.report() for k,v in sorted(priors.items())},
                'cells':{'|'.join(map(str,k)):v.report() for k,v in sorted(cells.items())},'supported_estimates':estimates,
                'positive_supported_cells':sum(v['ev_bps']>.1 for v in estimates.values()),'seconds':monotonic()-t}
        dest=root/'queue_ev_calibration_probe.json'; tmp=dest.with_suffix('.tmp')
        tmp.write_text(json.dumps(report,indent=2,allow_nan=False),encoding='utf-8'); os.replace(tmp,dest)
        print(json.dumps({k:v for k,v in report.items() if k not in ('cells','supported_estimates')},indent=2,allow_nan=False)); print('Supported cells:',len(estimates)); print('Local report:',dest)
        print('PASS: calibration pipeline only; profitability not evaluated')
        return 0
    finally:
        for pf in readers.values(): pf.close()

if __name__=='__main__': sys.exit(main())
