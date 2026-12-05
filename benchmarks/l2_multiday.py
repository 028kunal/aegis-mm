"""Local-only chronological calibration. Fixed hours, bounded acquisition, resumable receipts.
No development or holdout access. Never upload provider-derived results without permission.
"""
import argparse, hashlib, json, os, sys, time
from dataclasses import asdict
from pathlib import Path
from l2_acquire import ROOT,VENUE,SYMBOL,digest
from l2_checkpoint_probe import acquire,cache_size
from aegis_mm.l2_ingest import BOOK_COLUMNS,TRADE_COLUMNS
from aegis_mm.l2_stream import depths,trades,events
from aegis_mm.quote_ev import Config,QuoteEV,calibrate,NS
from aegis_mm.l2_multiday import plan,require_calibration_hour,pack_cells,unpack_cells,aggregate,Coverage


def key_for(dt,kind):
    require_calibration_hour(dt)
    if kind not in ('orderbook','trades'): raise ValueError('invalid kind')
    return f'{VENUE}/{dt:%Y-%m-%d/%H}/{SYMBOL}_{kind}.parquet'


def code_hash():
    names=['l2.py','l2_ingest.py','l2_stream.py','l2_features.py','queue_replay.py','quote_ev.py','l2_multiday.py','domain.py']
    paths=[ROOT/'src'/'aegis_mm'/n for n in names]+[Path(__file__),ROOT/'benchmarks'/'l2_acquire.py',ROOT/'benchmarks'/'l2_checkpoint_probe.py']
    return hashlib.sha256(''.join(digest(p) for p in paths).encode()).hexdigest()


def atomic(path,data):
    path.parent.mkdir(parents=True,exist_ok=True); tmp=path.with_suffix('.tmp')
    tmp.write_text(json.dumps(data,indent=2,sort_keys=True,allow_nan=False),encoding='utf-8'); os.replace(tmp,path)


def hour(dt,root,records,cap,signature,cfg,pq):
    files={}; readers={}; counters={}; coverage={}
    try:
        for kind,cols in (('orderbook',BOOK_COLUMNS),('trades',TRADE_COLUMNS)):
            key=key_for(dt,kind); path=acquire(root,key,records,cap)
            if path.stat().st_size>512*1024**2: raise ValueError('archive exceeds per-file cap')
            pf=readers[kind]=pq.ParquetFile(path)
            if not 0<pf.metadata.num_rows<=10_000_000 or set(cols)-set(pf.schema_arrow.names): raise ValueError('invalid schema or row cap')
            files[kind]={'key':key,'rows':pf.metadata.num_rows,'sha256':records[key]['sha256']}
        receipt=root/'calibration_receipts'/f'{dt:%Y-%m-%d_%H}.json'
        identity={'hour_utc':dt.isoformat(),'files':files,'config':asdict(cfg),'code_sha256':signature,'decoder':pq.__version__ if hasattr(pq,'__version__') else '21.0.0'}
        if receipt.exists():
            old=json.loads(receipt.read_text(encoding='utf-8'))
            if old.get('identity')==identity:
                rows=unpack_cells(old['cells']); counts=old['counts']
                if sum(s.attempts for s in rows.values())!=counts['attempts'] or any(v['rows']!=old['row_counts'].get(k) for k,v in files.items()): raise ValueError('cached receipt totals mismatch')
                return rows,old,True
        start=int(dt.timestamp())*NS; end=start+3600*NS
        def rows(kind,cols):
            count=0
            for batch in readers[kind].iter_batches(batch_size=16384,columns=list(cols),use_threads=False):
                for row in batch.to_pylist(): count+=1; yield row
            counters[kind]=count
        def covered(kind,stream,edge):
            c=Coverage(start,end,edge)
            for e in stream: c.add(e.timestamp_ns); yield e
            coverage[kind]=c.verify()
        b=covered('orderbook',depths(rows('orderbook',BOOK_COLUMNS),start,end),2*NS)
        t=covered('trades',trades(rows('trades',TRADE_COLUMNS),start,end),60*NS)
        counts,cells,priors=calibrate(events(b,t),start,end,cfg)
        if any(counters.get(k)!=v['rows'] for k,v in files.items()) or len(coverage)!=2 or sum(s.attempts for s in cells.values())!=counts['attempts']: raise ValueError('incomplete replay')
        out={'identity':identity,'counts':counts,'row_counts':counters,'coverage':coverage,'cells':pack_cells(cells)}
        atomic(receipt,out)
        return cells,out,False
    finally:
        for pf in readers.values(): pf.close()


def main():
    p=argparse.ArgumentParser(description=__doc__); p.add_argument('--scope',choices=('pilot','full'),default='pilot'); p.add_argument('--max-mib',type=int,default=1024); p.add_argument('--accept-personal-research-terms',action='store_true'); a=p.parse_args()
    if not a.accept_personal_research_terms or not 1<=a.max_mib<=8192: p.error('accept personal research terms and use 1–8192 MiB cap')
    import pyarrow as pa
    import pyarrow.parquet as pq
    if pa.__version__!='21.0.0': raise ValueError('pinned decoder required')
    root=ROOT/'data'/'raw'/'crypto_l2'; root.mkdir(parents=True,exist_ok=True)
    manifest=root/'manifest.json'; records=json.loads(manifest.read_text(encoding='utf-8')) if manifest.exists() else {}
    cfg=Config(); signature=code_hash(); t=time.monotonic(); completed=[]; receipts=[]
    for dt in plan(a.scope):
        cells,r,cached=hour(dt,root,records,a.max_mib*1024**2,signature,cfg,pq)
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
    report={'scope':'local calibration only; separate hourly reset; hypothetical independent quote labels, not portfolio PnL','calibration_scope':a.scope,'hours':len(completed),'days':len(days),'config':asdict(cfg),'code_sha256':signature,'receipts':receipts,'cells':pack_cells(cells),'side_rank':{'|'.join(map(str,k)):s.report() for k,s in sorted(priors.items())},'day_cells':{d:pack_cells(c) for d,c in days.items()},'supported_estimates':estimates,'positive_supported_cells':len(positive),'positive_cells':positive,'cache_bytes':cache_size(root),'seconds':time.monotonic()-t}
    dest=root/f'queue_ev_calibration_{a.scope}.json'; atomic(dest,report)
    print(json.dumps({k:v for k,v in report.items() if k not in ('receipts','cells','day_cells','supported_estimates','positive_cells')},indent=2,allow_nan=False)); print('Supported cells:',len(estimates)); print('Local report:',dest)
    print('PASS: calibration only; no development or holdout accessed; profitability not established')
    return 0

if __name__=='__main__': sys.exit(main())
