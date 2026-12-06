"""Fixed chronological calibration diagnostics, cached historical data only."""
import argparse, hashlib, json, sys
from dataclasses import asdict
from datetime import datetime
from pathlib import Path
from l2_multiday import ROOT, atomic, digest
from aegis_mm.l2_ingest import BOOK_COLUMNS, TRADE_COLUMNS
from aegis_mm.l2_multiday import Coverage
from aegis_mm.l2_stream import depths, trades, events
from aegis_mm.quote_ev import NS, Config
from aegis_mm.research.signals import FEATURE_NAMES
from aegis_mm.research.learning import label_events, validate, fit, evaluate, RANKS
sys.path.insert(0,str(ROOT/'scripts'))
from review_l2 import reconcile, verify_files, payload_hash


def read_hour(root, identity, pq):
    dt=datetime.fromisoformat(identity['hour_utc']); start=int(dt.timestamp())*NS;end=start+3600*NS
    readers={};counts={};coverage={}
    try:
        for kind,cols in (('orderbook',BOOK_COLUMNS),('trades',TRADE_COLUMNS)):
            meta=identity['files'][kind]; pf=readers[kind]=pq.ParquetFile(root/meta['key'])
            if pf.metadata.num_rows!=meta['rows'] or not 0<pf.metadata.num_rows<=10_000_000 or set(cols)-set(pf.schema_arrow.names): raise ValueError('archive schema/count mismatch')
        def rows(kind,cols):
            n=0
            for batch in readers[kind].iter_batches(batch_size=16384,columns=list(cols),use_threads=False):
                for r in batch.to_pylist(): n+=1;yield r
            counts[kind]=n
        def covered(kind,stream,edge):
            c=Coverage(start,end,edge)
            for e in stream: c.add(e.timestamp_ns);yield e
            coverage[kind]=c.verify()
        b=covered('orderbook',depths(rows('orderbook',BOOK_COLUMNS),start,end,levels=10),2*NS)
        t=covered('trades',trades(rows('trades',TRADE_COLUMNS),start,end),60*NS)
        result=label_events(events(b,t),start,end)
        if len(coverage)!=2 or any(counts.get(k)!=v['rows'] for k,v in identity['files'].items()): raise ValueError('incomplete label stream')
        validate(result); return result
    finally:
        for pf in readers.values(): pf.close()


def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--accept-personal-research-terms',action='store_true');a=p.parse_args()
    if not a.accept_personal_research_terms:p.error('accept personal research terms')
    import pyarrow as pa
    import pyarrow.parquet as pq
    if pa.__version__!='21.0.0':raise ValueError('pinned decoder required')
    root=ROOT/'data'/'raw'/'crypto_l2'; source=root/'expanded_cycle_calibration_screen.json'
    report=json.loads(source.read_text(encoding='utf-8'));reconcile(report);verify_files(report,root,ROOT)
    files=[Path(__file__),*sorted((ROOT/'src'/'aegis_mm'/'research').glob('*.py'))]
    experiment={'schema':1,'source':digest(source),'code':hashlib.sha256(''.join(digest(f) for f in files).encode()).hexdigest(),'features':list(FEATURE_NAMES),'ranks':list(RANKS),'config':asdict(Config()),'decoder':pa.__version__}
    dest=root/'quote_learning_receipts'/payload_hash(experiment);days={d:[] for d in ('2026-11-01','2026-11-02','2026-11-03')}
    sessions=sorted(report['sessions'],key=lambda s:s['hour'])
    for i,s in enumerate(sessions,1):
        h=s['hour'];identity=s['identity']; path=dest/(h[:10]+'_'+h[11:13]+'.json')
        if path.exists():
            old=json.loads(path.read_text(encoding='utf-8'));rows=old['rows']
            if old['identity']!=identity or old['experiment']!=experiment or old['sha256']!=payload_hash(rows):raise ValueError('label receipt mismatch')
        else:
            # Canonicalize tuples through JSON for a consistent receipt hash.
            rows=json.loads(json.dumps(read_hour(root,identity,pq),allow_nan=False))
            dest.mkdir(parents=True,exist_ok=True);atomic(path,{'identity':identity,'experiment':experiment,'rows':rows,'sha256':payload_hash(rows)})
        validate(rows)
        start=int(datetime.fromisoformat(h).timestamp())*NS
        if any(not start<=r['ts']<start+3600*NS for r in rows):raise ValueError('label receipt time mismatch')
        days[h[:10]].extend(rows)
        print(f'[{i}/{len(sessions)}] label receipt verified',flush=True)
    train,validation,diagnostic=days.values()
    models={};scores={}
    for name,indices in [('constant',()),('simple',(0,1,2,3,4,5,6)),('continuous',tuple(range(len(FEATURE_NAMES))))]:
        m=fit(train,indices);models[name]=asdict(m);scores[name]={'train':evaluate(m,train),'next_day':evaluate(m,validation),'third_day':evaluate(m,diagnostic)}
        print(name+': chronological calibration diagnostics complete',flush=True)
    checks={}
    for period in ('next_day','third_day'):
        full=scores['continuous'][period];simple=scores['simple'][period];base=scores['constant'][period]
        checks[period]={'brier_improves_both':full['brier']<min(simple['brier'],base['brier']),
                        'conditional_net_mae_improves_both':all(v['conditional_net_mae_bps'] is not None for v in (full,simple,base)) and full['conditional_net_mae_bps']<min(simple['conditional_net_mae_bps'],base['conditional_net_mae_bps']),
                        'missing_labels_zero':full['missing']==0}
    output=root/'quote_learning_calibration.json'
    atomic(output,{'scope':'local only; prior calibration dates; counterfactual fill labels, not portfolio PnL; no independent holdout or candidate promotion','experiment':experiment,'split':{'train':'2026-11-01','next_day':'2026-11-02','third_day':'2026-11-03'},'models':models,'scores':scores,'diagnostic_checks':checks})
    print('PASS: chronological model diagnostics complete; no strategy nominated')
    print('Local model comparison checks:',json.dumps(checks))
    print('Local-only report:',output)

if __name__=='__main__':main()
