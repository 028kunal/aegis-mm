"""Probe recent calibration-only checkpoint files. No strategy results or holdout access."""
import argparse
from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.parse import urlencode
import sys

from l2_acquire import ROOT, BASE, VENUE, SYMBOL, digest, valid_header, fetch
from l2_probe import decoded_file
from aegis_mm.l2_ingest import BOOK_COLUMNS, TRADE_COLUMNS, audit_book, audit_trades

START = datetime(2026, 11, 1, 20, tzinfo=timezone.utc)
HOUR_NS = 3600 * 10**9


def candidates():
    return tuple(START + timedelta(hours=i) for i in range(3))


def key_for(dt, kind):
    if dt not in candidates() or kind not in ('orderbook','trades'):
        raise ValueError('outside frozen calibration probe')
    return f'{VENUE}/{dt:%Y-%m-%d/%H}/{SYMBOL}_{kind}.parquet'


def cache_size(root):
    return sum(p.stat().st_size for p in root.rglob('*') if p.is_file() and
               (p.name.endswith('.parquet') or p.name.endswith('.parquet.zst')))


def acquire(root, key, records, cap):
    path = root/key
    total = cache_size(root)
    if total > cap:
        raise ValueError('cache exceeds cap')
    if not path.exists():
        url = BASE+'?'+urlencode({'file':key})
        print('Downloading',key,flush=True)
        n=fetch(url,path,cap-total)
        records[key]={'url':url,'bytes':n,'sha256':digest(path)}
        target=root/'manifest.json'
        tmp=target.with_suffix('.tmp')
        tmp.write_text(json.dumps(records,indent=2,sort_keys=True),encoding='utf-8')
        os.replace(tmp,target)
    record=records.get(key)
    if not record or record['bytes']!=path.stat().st_size or record['sha256']!=digest(path) or not valid_header(path):
        raise ValueError('cache integrity mismatch: '+key)
    return path


def inspect(path, root, dt, kind, decoded_cap, pa, pq):
    start=int(dt.timestamp())*10**9
    cols=BOOK_COLUMNS if kind=='orderbook' else TRADE_COLUMNS
    with TemporaryDirectory(prefix='checkpoint-',dir=root) as temp:
        decoded=decoded_file(path,Path(temp)/'decoded.parquet',pa,decoded_cap)
        pf=pq.ParquetFile(decoded)
        try:
            info={'schema':{f.name:str(f.type) for f in pf.schema_arrow},'metadata_rows':pf.metadata.num_rows,
                  'decoded_bytes':decoded.stat().st_size}
            if set(cols)-set(pf.schema_arrow.names):
                raise ValueError('missing required columns')
            if kind=='orderbook':
                head=next(pf.iter_batches(batch_size=1,columns=['event_type'],use_threads=False),None)
                info['starts_with_snapshot']=bool(head is not None and head.num_rows and head.column(0)[0].as_py()=='snapshot')
                if not info['starts_with_snapshot']:
                    info['error']='no initial checkpoint; skip by availability only'
                    return info
            rows=(row for batch in pf.iter_batches(batch_size=16384,columns=list(cols),use_threads=False) for row in batch.to_pylist())
            info['audit']=(audit_book if kind=='orderbook' else audit_trades)(rows,start,start+HOUR_NS)
            if info['audit'].get('rows') != info['metadata_rows']:
                raise ValueError('row count mismatch')
            return info
        finally:
            pf.close()


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--max-mib',type=int,default=256)
    p.add_argument('--max-decoded-mib',type=int,default=512)
    p.add_argument('--accept-personal-research-terms',action='store_true')
    a=p.parse_args()
    if not a.accept_personal_research_terms or not 1<=a.max_mib<=4096 or not 1<=a.max_decoded_mib<=4096:
        p.error('accept personal research terms and use caps 1–4096 MiB')
    import pyarrow as pa
    import pyarrow.parquet as pq
    root=ROOT/'data'/'raw'/'crypto_l2'; root.mkdir(parents=True,exist_ok=True)
    manifest=root/'manifest.json'
    records=json.loads(manifest.read_text(encoding='utf-8')) if manifest.exists() else {}
    report={'scope':'calibration-only checkpoint probe; no strategy evaluation','split':{'calibration':'2026-11-01/03','development':'2026-11-04/05','holdout':'2026-11-06/10'},'attempts':{},'strict_checkpoint_pass':False}
    for dt in candidates():
        entry=report['attempts'][dt.isoformat()]={}
        for kind in ('orderbook','trades'):
            try:
                path=acquire(root,key_for(dt,kind),records,a.max_mib*1024**2)
                info=inspect(path,root,dt,kind,a.max_decoded_mib*1024**2,pa,pq)
                entry[kind]=info
                print(dt.isoformat(),kind,'PASS' if info.get('audit',{}).get('strict_probe_pass') else 'BLOCKED',flush=True)
                if not info.get('audit',{}).get('strict_probe_pass'):
                    break
            except Exception as exc:
                entry[kind]={'error':f'{type(exc).__name__}: {exc}'}
                print(dt.isoformat(),kind,entry[kind]['error'],flush=True)
                break
        if all(entry.get(k,{}).get('audit',{}).get('strict_probe_pass') for k in ('orderbook','trades')):
            report.update(strict_checkpoint_pass=True,selected_hour_utc=dt.isoformat())
            break
    report['cached_bytes']=cache_size(root)
    output=root/'checkpoint_probe_audit.json'
    output.write_text(json.dumps(report,indent=2),encoding='utf-8')
    print(json.dumps(report,indent=2)); print('Local audit:',output)
    print('PASS: recent anchored hour, no strategy evaluation' if report['strict_checkpoint_pass'] else 'BLOCKED: no verified checkpoint hour')
    return 0 if report['strict_checkpoint_pass'] else 2


if __name__=='__main__':
    sys.exit(main())
