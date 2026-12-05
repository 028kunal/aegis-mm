"""Local calibration-period portfolio diagnostic. No downloads or holdout access."""
import argparse,json,sys,time
from datetime import datetime
from dataclasses import asdict
from collections import defaultdict
from l2_multiday import ROOT, key_for, code_hash, atomic, digest
from aegis_mm.l2_multiday import require_calibration_hour, plan, aggregate, pack_cells, unpack_cells, Coverage
from aegis_mm.l2_pilot_recovery import candidates
from aegis_mm.l2_ingest import BOOK_COLUMNS,TRADE_COLUMNS
from aegis_mm.l2_stream import depths,trades,events
from aegis_mm.quote_ev import Config, QuoteEV, NS
from aegis_mm.l2_portfolio import PortfolioConfig, replay, USD_UNITS, STRATEGIES


def load_calibration(root):
    report=json.loads((root/'queue_ev_calibration_pilot_recovered.json').read_text(encoding='utf-8'))
    if report['calibration_scope']!='pilot_recovered' or report['config']!=asdict(Config()) or report['code_sha256']!=code_hash():
        raise ValueError('calibration identity mismatch; do not refit silently')
    receipts=report['receipts']; hours=[]; selected=[]
    if len(receipts)!=len(plan('pilot')): raise ValueError('incomplete calibration')
    for slot,identity in zip(plan('pilot'),receipts):
        dt=require_calibration_hour(datetime.fromisoformat(identity['hour_utc']))
        if dt not in candidates(slot): raise ValueError('unapproved calibration hour')
        if identity['config']!=report['config'] or identity['code_sha256']!=report['code_sha256'] or identity['decoder']!='21.0.0': raise ValueError('receipt configuration mismatch')
        r=json.loads((root/'calibration_receipts'/f'{dt:%Y-%m-%d_%H}.json').read_text(encoding='utf-8'))
        if r['identity']!=identity: raise ValueError('receipt identity mismatch')
        for kind in ('orderbook','trades'):
            meta=identity['files'][kind]; expected=key_for(dt,kind)
            if meta['key']!=expected or not (root/expected).is_file() or digest(root/expected)!=meta['sha256']: raise ValueError('missing or altered calibration archive')
        cells=unpack_cells(r['cells'])
        if sum(s.attempts for s in cells.values())!=r['counts']['attempts']: raise ValueError('receipt count mismatch')
        hours.append((dt,cells)); selected.append((dt,identity))
    cells,priors,days=aggregate(hours)
    if pack_cells(cells)!=report['cells'] or {d:pack_cells(c) for d,c in days.items()}!=report['day_cells']: raise ValueError('calibration aggregation mismatch')
    return selected,QuoteEV(cells,priors)


def session(root,dt,identity,model,pq,cfg,*,names=STRATEGIES,policies=None,levels=10):
    readers={}; counts={}; coverage={}
    start=int(dt.timestamp())*NS; end=start+3600*NS
    try:
        for kind,cols in (('orderbook',BOOK_COLUMNS),('trades',TRADE_COLUMNS)):
            meta=identity['files'][kind]; pf=readers[kind]=pq.ParquetFile(root/meta['key'])
            if pf.metadata.num_rows!=meta['rows'] or not 0<pf.metadata.num_rows<=10_000_000 or set(cols)-set(pf.schema_arrow.names): raise ValueError('archive schema/count mismatch')
        def rows(kind,cols):
            count=0
            for batch in readers[kind].iter_batches(batch_size=16384,columns=list(cols),use_threads=False):
                for row in batch.to_pylist(): count+=1; yield row
            counts[kind]=count
        def covered(kind,stream,edge):
            c=Coverage(start,end,edge)
            for e in stream: c.add(e.timestamp_ns); yield e
            coverage[kind]=c.verify()
        b=covered('orderbook',depths(rows('orderbook',BOOK_COLUMNS),start,end,levels=levels),2*NS)
        t=covered('trades',trades(rows('trades',TRADE_COLUMNS),start,end),60*NS)
        event_counts,results=replay(events(b,t),start,end,model,cfg,names,policies)
        if len(coverage)!=2 or any(counts.get(k)!=m['rows'] for k,m in identity['files'].items()): raise ValueError('incomplete replay')
        return {'hour':dt.isoformat(),'identity':identity,'event_counts':event_counts,'coverage':coverage,'results':results}
    finally:
        for pf in readers.values(): pf.close()


def summarize(sessions,names=STRATEGIES):
    out={}
    for name in names:
        rows=[r for s in sessions for r in s['results'] if r['strategy']==name]
        if len(rows)!=len(sessions): raise ValueError('missing strategy results')
        if any(r['liquidated_units'] is None for r in rows): total=None
        else: total=sum(r['liquidated_units'] for r in rows)/USD_UNITS
        out[name]={'hours':len(rows),'liquidated_net_usdt':total,'marked_net_usdt':sum(r['marked_units'] for r in rows)/USD_UNITS,
                   'realized_gross_usdt':sum(r['realized_gross_units'] for r in rows)/USD_UNITS,
                   'maker_fees_usdt':sum(r['maker_fee_units'] for r in rows)/USD_UNITS,
                   'liquidation_fees_usdt':sum(r['liquidation_fee_units'] for r in rows)/USD_UNITS,
                   'positive_hours':sum(r['liquidated_units'] is not None and r['liquidated_units']>0 for r in rows),
                   'two_sided_hours':sum(r['paired_atoms']>0 for r in rows),'paired_btc':sum(r['paired_atoms'] for r in rows)/10**8,
                   'fills':sum(r['counts'].get('fills',0) for r in rows),'quotes':sum(r['counts'].get('submitted',0) for r in rows),
                   'halts':sum(r['halt'] is not None for r in rows),'ambiguous_orders':sum(r['ambiguous_orders'] for r in rows),
                   'incomplete_liquidations':sum(r['liquidated_units'] is None for r in rows),
                   'max_drawdown_usdt':max(r['max_drawdown_units'] for r in rows)/USD_UNITS,
                   'max_position_btc':max(r['max_position_atoms'] for r in rows)/10**8}
    return out


def main():
    p=argparse.ArgumentParser(description=__doc__); p.add_argument('--accept-personal-research-terms',action='store_true'); a=p.parse_args()
    if not a.accept_personal_research_terms: p.error('accept personal research terms')
    import pyarrow as pa
    import pyarrow.parquet as pq
    if pa.__version__!='21.0.0': raise ValueError('pinned decoder required')
    root=ROOT/'data'/'raw'/'crypto_l2'; selected,model=load_calibration(root); cfg=PortfolioConfig(); sessions=[]; t=time.monotonic()
    for dt,identity in selected:
        r=session(root,dt,identity,model,pq,cfg); sessions.append(r)
        print(dt.isoformat(),json.dumps({x['strategy']: {'net_usdt': None if x['liquidated_units'] is None else x['liquidated_units']/USD_UNITS,'fills':x['counts'].get('fills',0),'paired_btc':x['paired_atoms']/10**8} for x in r['results']}),flush=True)
    summary=summarize(sessions)
    dest=root/'portfolio_calibration_diagnostic.json'
    atomic(dest,{'scope':'local in-sample calibration-hour portfolio diagnostic; not independent validation; independent hourly cash resets; no development or holdout',
                 'config':asdict(cfg),'sessions':sessions,'summary':summary,'seconds':time.monotonic()-t})
    print(json.dumps(summary,indent=2,allow_nan=False)); print('Local report:',dest)
    print('PASS: funded portfolio diagnostics completed; sustained profitability not established')
    return 0
if __name__=='__main__': sys.exit(main())
