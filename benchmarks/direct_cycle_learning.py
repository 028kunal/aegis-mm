"""Local-only direct-cycle diagnostic on previously accepted calibration hours."""
import argparse
import hashlib
import json
import sys
from dataclasses import asdict
from datetime import datetime
from pathlib import Path
from l2_multiday import ROOT, atomic, digest
from aegis_mm.l2_ingest import BOOK_COLUMNS, TRADE_COLUMNS
from aegis_mm.l2_stream import depths, trades, events
from aegis_mm.l2_multiday import Coverage
from aegis_mm.quote_ev import NS
from aegis_mm.research.cycles import BLOCK, ACTIONS, DAYS, MODELS, MARGIN, config, labels, validate, assess
from aegis_mm.research.signals import FEATURE_NAMES
sys.path.insert(0,str(ROOT/'scripts'))
from review_l2 import reconcile, verify_files, payload_hash


def read(path):
    return json.loads(path.read_text(encoding='utf-8'))


def read_hour(root, identity, pq, cfg):
    start=int(datetime.fromisoformat(identity['hour_utc']).timestamp())*NS
    end=start+3600*NS
    readers={}; counts={}; coverage={}
    try:
        for kind,cols in (('orderbook',BOOK_COLUMNS),('trades',TRADE_COLUMNS)):
            meta=identity['files'][kind]; pf=readers[kind]=pq.ParquetFile(root/meta['key'])
            if pf.metadata.num_rows!=meta['rows'] or not 0<pf.metadata.num_rows<=10_000_000 or set(cols)-set(pf.schema_arrow.names):
                raise ValueError('archive schema/count mismatch')
        def rows(kind,cols):
            n=0
            for batch in readers[kind].iter_batches(batch_size=16384,columns=list(cols),use_threads=False):
                for row in batch.to_pylist():
                    n+=1;yield row
            counts[kind]=n
        def covered(kind,stream,edge):
            c=Coverage(start,end,edge)
            for e in stream:
                c.add(e.timestamp_ns);yield e
            coverage[kind]=c.verify()
        b=covered('orderbook',depths(rows('orderbook',BOOK_COLUMNS),start,end,levels=100),2*NS)
        t=covered('trades',trades(rows('trades',TRADE_COLUMNS),start,end),60*NS)
        result=labels(events(b,t),start,end,cfg)
        if len(coverage)!=2 or any(counts.get(k)!=m['rows'] for k,m in identity['files'].items()):
            raise ValueError('incomplete cycle label stream')
        return result
    finally:
        for pf in readers.values():pf.close()


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--accept-personal-research-terms',action='store_true');a=p.parse_args()
    if not a.accept_personal_research_terms:p.error('accept personal research terms')
    import pyarrow as pa
    import pyarrow.parquet as pq
    if pa.__version__!='21.0.0':raise ValueError('pinned decoder required')
    root=ROOT/'data'/'raw'/'crypto_l2';source=root/'expanded_cycle_calibration_screen.json'
    report=read(source);reconcile(report);verify_files(report,root,ROOT)
    cfg=config();src=ROOT/'src'/'aegis_mm'
    paths=[Path(__file__),src/'research'/'cycles'/'__init__.py',src/'research'/'learning.py',src/'research'/'signals.py',*(src/n for n in ('l2.py','l2_stream.py','l2_ingest.py','l2_portfolio.py','l2_cycle.py','queue_replay.py','ledger.py','domain.py','order_book.py','quote_ev.py','l2_multiday.py','l2_features.py')),ROOT/'scripts'/'review_l2.py']
    exp={'schema':1,'source':digest(source),'code':hashlib.sha256(''.join(digest(f) for f in paths).encode()).hexdigest(),
         'decoder':pa.__version__,'config':asdict(cfg),'block_ns':BLOCK,'features':list(FEATURE_NAMES),'actions':list(ACTIONS),
         'models':{n:list(ix) for n,ix in MODELS.items()},'margin_bps':MARGIN,'depth_levels':100,'dates':list(DAYS)}
    dest=root/'direct_cycle_receipts'/payload_hash(exp); days={d:[] for d in DAYS}
    sessions=sorted(report['sessions'],key=lambda s:s['hour'])
    for i,s in enumerate(sessions,1):
        h=s['hour'];identity=s['identity'];path=dest/(h[:10]+'_'+h[11:13]+'.json')
        start=int(datetime.fromisoformat(h).timestamp())*NS
        if path.exists():
            old=read(path);blocks=old['blocks']
            if old['identity']!=identity or old['experiment']!=exp or old['sha256']!=payload_hash(blocks):raise ValueError('cycle receipt mismatch')
        else:
            blocks=json.loads(json.dumps(read_hour(root,identity,pq,cfg),allow_nan=False))
            validate(blocks,start,start+3600*NS,cfg)
            atomic(path,{'identity':identity,'experiment':exp,'blocks':blocks,'sha256':payload_hash(blocks)})
        validate(blocks,start,start+3600*NS,cfg)
        days[h[:10]].extend(blocks)
        print(f'[{i}/{len(sessions)}] direct cycle receipt verified',flush=True)
    models,quality,outcomes,gates,eligible=assess(days)
    output=root/'direct_cycle_learning_calibration.json'
    atomic(output,{'scope':'local calibration; independent fixed 120-second funded blocks; counterfactual candidates share tape; selected policy chooses at most one action per block; no continuous portfolio or holdout claim','experiment':exp,'quality':quality,'models':{n:asdict(m) if m else None for n,m in models.items()},'outcomes':outcomes,'gates':gates,'eligible_for_development':eligible})
    print('PASS: fixed cycle diagnostic completed; economic verdict:', 'ELIGIBLE FOR DEVELOPMENT ONLY' if eligible else 'NOT ELIGIBLE')
    print('Local gate results:',json.dumps(gates));print('Local-only report:',output)

if __name__=='__main__':main()
