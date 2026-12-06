"""No-download feature diagnostic on three fixed cached calibration hours.
No fitting, labels, order simulation or holdout access. Results remain local.
"""
import argparse
import hashlib
import sys
from collections import Counter
from pathlib import Path
from l2_multiday import ROOT, atomic, digest
from l2_portfolio_diagnostic import load_calibration
from aegis_mm.l2_ingest import BOOK_COLUMNS, TRADE_COLUMNS
from aegis_mm.l2_multiday import Coverage
from aegis_mm.l2_stream import depths, trades, events
from aegis_mm.quote_ev import NS, Config
from aegis_mm.domain import Side
from aegis_mm.l2 import Depth
from aegis_mm.research.signals import Signals, FEATURE_NAMES, HORIZONS, LEVELS, MAX_DEPTH_GAP, WARMUP


def audit_events(stream, start, end):
    engine = Signals(); counts = Counter(); last_slot = -1; stats = {}; sampled = 0
    for e in stream:
        if not start <= e.timestamp_ns < end: raise ValueError('event outside audit interval')
        frame = engine.push(e)
        counts['depth' if isinstance(e,Depth) else 'trade'] += 1
        if frame is None: continue
        if not frame.ready: counts['warmup_depth'] += 1; continue
        slot = (frame.timestamp_ns-start)//NS
        if slot == last_slot: continue
        last_slot = slot; sampled += 1
        for side, levels in ((Side.BUY,frame.bids),(Side.SELL,frame.asks)):
            for rank in (0,1,4,9):
                if rank >= len(levels): counts['unobserved_level'] += 1; continue
                counts['vectors'] += 1
                vector = frame.quote_vector(side,rank,Config().quantity)
                for name, v in zip(FEATURE_NAMES,vector):
                    r = stats.setdefault(name,{'min':v,'max':v,'sum':0.})
                    r['min']=min(r['min'],v); r['max']=max(r['max'],v); r['sum']+=v
    if not sampled or not counts['vectors']: raise ValueError('no usable feature observations')
    return {'counts':dict(counts),'sampled_seconds':sampled,'depth_gap_resets':engine.resets,
            'feature_summary':{n:{'min':v['min'],'max':v['max'],'mean':v['sum']/counts['vectors']} for n,v in stats.items()}}


def audit_hour(root, dt, identity, pq):
    start=int(dt.timestamp())*NS; end=start+3600*NS
    readers={}; counts={}; coverage={}
    try:
        for kind, cols in (('orderbook',BOOK_COLUMNS),('trades',TRADE_COLUMNS)):
            meta=identity['files'][kind]; pf=readers[kind]=pq.ParquetFile(root/meta['key'])
            if pf.metadata.num_rows!=meta['rows'] or not 0<pf.metadata.num_rows<=10_000_000 or set(cols)-set(pf.schema_arrow.names): raise ValueError('archive schema/count mismatch')
        def rows(kind,cols):
            count=0
            for batch in readers[kind].iter_batches(batch_size=16384,columns=list(cols),use_threads=False):
                for r in batch.to_pylist(): count+=1; yield r
            counts[kind]=count
        def covered(kind,stream,edge):
            c=Coverage(start,end,edge)
            for e in stream: c.add(e.timestamp_ns); yield e
            coverage[kind]=c.verify()
        b=covered('orderbook',depths(rows('orderbook',BOOK_COLUMNS),start,end,levels=10),2*NS)
        t=covered('trades',trades(rows('trades',TRADE_COLUMNS),start,end),60*NS)
        result=audit_events(events(b,t),start,end)
        if len(coverage)!=2 or any(counts.get(k)!=v['rows'] for k,v in identity['files'].items()): raise ValueError('incomplete feature audit')
        return {'hour':dt.isoformat(),'identity':identity,'coverage':coverage,**result}
    finally:
        for pf in readers.values(): pf.close()


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--accept-personal-research-terms',action='store_true'); a=p.parse_args()
    if not a.accept_personal_research_terms: p.error('accept personal research terms')
    import pyarrow as pa
    import pyarrow.parquet as pq
    if pa.__version__!='21.0.0': raise ValueError('pinned decoder required')
    root=ROOT/'data'/'raw'/'crypto_l2'
    selected,_=load_calibration(root)
    noon=[(dt,identity) for dt,identity in selected if dt.hour==12]
    if [dt.day for dt,_ in noon]!=[1,2,3]: raise ValueError('three fixed noon calibration hours required')
    results=[]
    for i,(dt,identity) in enumerate(noon,1):
        results.append(audit_hour(root,dt,identity,pq)); print(f'[{i}/3] feature audit PASS',flush=True)
    signature=hashlib.sha256(''.join(digest(p) for p in (Path(__file__),ROOT/'src'/'aegis_mm'/'research'/'signals.py')).encode()).hexdigest()
    output=root/'signal_feature_audit.json'
    atomic(output,{'scope':'local calibration-only feature audit; no model or profitability claim','source_sha256':signature,'decoder':pa.__version__,'feature_names':FEATURE_NAMES,'half_lives_ns':HORIZONS,'depth_levels':LEVELS,'max_depth_gap_ns':MAX_DEPTH_GAP,'warmup_ns':WARMUP,'sessions':results})
    print('PASS: three fixed calibration hours; feature schema and chronology verified; no new downloads')
    print('Local-only report:',output)
    return 0

if __name__=='__main__': sys.exit(main())
