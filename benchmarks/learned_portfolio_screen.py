"""Local fixed next-day/third-day diagnostic, no downloads or holdout access."""
import argparse, hashlib, json, sys
from dataclasses import asdict
from datetime import datetime
from pathlib import Path
from l2_multiday import ROOT, atomic, digest
from l2_portfolio_diagnostic import summarize
from aegis_mm.l2_ingest import BOOK_COLUMNS, TRADE_COLUMNS
from aegis_mm.l2_stream import depths,trades,events
from aegis_mm.l2_multiday import Coverage
from aegis_mm.quote_ev import Config, NS
from aegis_mm.research.signals import FEATURE_NAMES
from aegis_mm.research.learning import RANKS
from aegis_mm.research.policy import NAMES, INDICES, DAYS, config, load_model, missing_audit, replay, assess
sys.path.insert(0,str(ROOT/'scripts'))
from review_l2 import reconcile,verify_files,payload_hash

def read(p): return json.loads(p.read_text(encoding='utf-8'))

def original_experiment(source):
    # Exact Phase 22 source set; new nested modules must not invalidate old receipts.
    research=ROOT/'src'/'aegis_mm'/'research'
    files=[ROOT/'benchmarks'/'learn_quote_models.py',*(research/n for n in ('__init__.py','learning.py','signals.py'))]
    return {'schema':1,'source':digest(source),'code':hashlib.sha256(''.join(digest(f) for f in files).encode()).hexdigest(),'features':list(FEATURE_NAMES),'ranks':list(RANKS),'config':asdict(Config()),'decoder':'21.0.0'}

def load(root):
    source=root/'expanded_cycle_calibration_screen.json';base=read(source);reconcile(base);verify_files(base,root,ROOT)
    model_path=root/'quote_learning_calibration.json';report=read(model_path);exp=original_experiment(source)
    if report['experiment']!=exp or report['split']!={'train':'2026-11-01','next_day':DAYS[0],'third_day':DAYS[1]}:raise ValueError('learning experiment mismatch')
    if set(report['models'])!=set(INDICES):raise ValueError('model set mismatch')
    models={n:load_model(report['models'][n],idx) for n,idx in INDICES.items()}
    dest=root/'quote_learning_receipts'/payload_hash(exp); days={d:[] for d in ('2026-11-01',*DAYS)}
    sessions=sorted(base['sessions'],key=lambda s:s['hour'])
    for s in sessions:
        h=s['hour'];r=read(dest/(h[:10]+'_'+h[11:13]+'.json'))
        if r['identity']!=s['identity'] or r['experiment']!=exp or r['sha256']!=payload_hash(r['rows']):raise ValueError('label receipt mismatch')
        start=int(datetime.fromisoformat(h).timestamp())*NS
        if any(not start<=x['ts']<start+3600*NS for x in r['rows']):raise ValueError('label time mismatch')
        days[h[:10]].extend(r['rows'])
    audits={d:missing_audit(r) for d,r in days.items()}
    for n,m in models.items():
        if m.attempts!=audits['2026-11-01']['attempts'] or m.labeled_fills!=sum(bool(r['filled']) and not r['missing'] for r in days['2026-11-01']):raise ValueError('model training count mismatch')
        for d,period in zip(days,('train','next_day','third_day')):
            score=report['scores'][n][period];a=audits[d]
            if (score['attempts'],score['fill_attempts'],score['missing'])!=(a['attempts'],a['filled_attempts'],a['flagged_attempts']):raise ValueError('diagnostic count mismatch')
    # Refit only on Nov 1, not on the two diagnostic days; verify saved coefficients.
    from aegis_mm.research.learning import fit
    for n,idx in INDICES.items():
        if fit(days['2026-11-01'],idx)!=models[n]:raise ValueError('saved model coefficients do not reproduce')
    return [s for s in sessions if s['hour'][:10] in DAYS],models,audits,digest(model_path)

def session(root,s,models,pq,cfg):
    h=s['hour'];identity=s['identity'];start=int(datetime.fromisoformat(h).timestamp())*NS;end=start+3600*NS
    readers={};counts={};coverage={}
    try:
        for kind,cols in (('orderbook',BOOK_COLUMNS),('trades',TRADE_COLUMNS)):
            meta=identity['files'][kind];pf=readers[kind]=pq.ParquetFile(root/meta['key'])
            if pf.metadata.num_rows!=meta['rows'] or not 0<pf.metadata.num_rows<=10_000_000 or set(cols)-set(pf.schema_arrow.names):raise ValueError('archive schema/count mismatch')
        def rows(kind,cols):
            n=0
            for batch in readers[kind].iter_batches(batch_size=16384,columns=list(cols),use_threads=False):
                for row in batch.to_pylist():n+=1;yield row
            counts[kind]=n
        def covered(kind,stream,edge):
            c=Coverage(start,end,edge)
            for e in stream:c.add(e.timestamp_ns);yield e
            coverage[kind]=c.verify()
        b=covered('orderbook',depths(rows('orderbook',BOOK_COLUMNS),start,end,levels=10),2*NS)
        t=covered('trades',trades(rows('trades',TRADE_COLUMNS),start,end),60*NS)
        cnt,results,decisions=replay(events(b,t),start,end,models,cfg)
        if len(coverage)!=2 or any(counts.get(k)!=m['rows'] for k,m in identity['files'].items()):raise ValueError('incomplete replay')
        return {'hour':h,'identity':identity,'event_counts':cnt,'coverage':coverage,'results':results,'policy_counts':decisions}
    finally:
        for pf in readers.values():pf.close()

def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--accept-personal-research-terms',action='store_true');a=p.parse_args()
    if not a.accept_personal_research_terms:p.error('accept personal research terms')
    import pyarrow as pa
    import pyarrow.parquet as pq
    if pa.__version__!='21.0.0':raise ValueError('pinned decoder required')
    root=ROOT/'data'/'raw'/'crypto_l2';source,models,audits,model_hash=load(root);cfg=config()
    print('PASS: original label receipts and November 1 fitted models reproduced',flush=True)
    print('Local label coverage gates:',json.dumps({d:v['acceptable'] for d,v in audits.items()}),flush=True)
    paths=[Path(__file__),ROOT/'src'/'aegis_mm'/'research'/'policy'/'__init__.py',ROOT/'scripts'/'review_l2.py',ROOT/'benchmarks'/'l2_portfolio_diagnostic.py']
    exp={'schema':1,'code':hashlib.sha256(''.join(digest(f) for f in paths).encode()).hexdigest(),'model':model_hash,'source':digest(root/'expanded_cycle_calibration_screen.json'),'config':asdict(cfg),'names':list(NAMES),'hours':[s['hour'] for s in source],'decoder':pa.__version__}
    dest=root/'learned_portfolio_receipts'/payload_hash(exp);out=[]
    for i,s in enumerate(source,1):
        h=s['hour'];path=dest/(h[:10]+'_'+h[11:13]+'.json')
        if path.exists():
            old=read(path);r=old['result']
            if old['experiment']!=exp or r['identity']!=s['identity'] or r['hour']!=h or old['sha256']!=payload_hash(r):raise ValueError('portfolio receipt mismatch')
        else:
            r=session(root,s,models,pq,cfg);atomic(path,{'experiment':exp,'result':r,'sha256':payload_hash(r)})
        out.append(r);print(f'[{i}/{len(source)}] matched replay receipt verified',flush=True)
    metrics,gates,eligible=assess(out,audits)
    report=root/'learned_portfolio_diagnostic.json'
    atomic(report,{'scope':'local calibration-period diagnostic; hourly resets; passive exit proxy; not independent or live evidence','experiment':exp,'missing_label_audit':audits,'sessions':out,'summary':summarize(out,NAMES),'metrics':metrics,'gates':gates,'eligible_for_development':eligible})
    print('PASS: matched diagnostic completed; economic gate verdict:', 'ELIGIBLE FOR DEVELOPMENT ONLY' if eligible else 'NOT ELIGIBLE')
    print('Local gate results:',json.dumps(gates));print('Local-only report:',report)
if __name__=='__main__':main()
