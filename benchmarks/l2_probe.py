"""Local-only schema and exchange-sequence diagnostic; never uploads raw rows."""
import argparse
from datetime import datetime, timezone
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import sys

from l2_acquire import plan, digest, ROOT
from aegis_mm.l2_ingest import BOOK_COLUMNS, TRADE_COLUMNS, audit_book, audit_trades


def decoded_file(path, dest, pa, cap):
    with path.open('rb') as f:
        magic=f.read(4)
    if magic == b'PAR1':
        if path.stat().st_size > cap:
            raise ValueError('Parquet exceeds configured decode limit')
        return path
    if magic != b'\x28\xb5\x2f\xfd':
        raise ValueError('unexpected compression signature')
    count=0
    with pa.input_stream(str(path),compression='zstd') as inp, dest.open('wb') as out:
        while block := inp.read(1024*1024):
            count += len(block)
            if count > cap:
                raise ValueError('decompressed bytes exceed configured cap')
            out.write(block)
    with dest.open('rb') as f:
        if f.read(4) != b'PAR1':
            raise ValueError('decoded file is not Parquet')
    return dest


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--max-decoded-mib',type=int,default=512)
    args=p.parse_args()
    if not 1 <= args.max_decoded_mib <= 4096:
        p.error('decode cap must be 1–4096 MiB')
    try:
        import pyarrow as pa
        import pyarrow.parquet as pq
    except ImportError:
        raise SystemExit('Optional decoder missing: python -m pip install -r requirements-l2.lock')
    root=ROOT/'data'/'raw'/'crypto_l2'
    manifest=json.loads((root/'manifest.json').read_text(encoding='utf-8'))
    start=int(datetime(2025,8,1,20,tzinfo=timezone.utc).timestamp())*10**9
    end=start+3600*10**9
    report={'scope':'local schema/sequence probe; no execution or PnL', 'decoder':pa.__version__, 'files':{}}
    for key in plan('probe'):
        source=root/key
        entry=manifest[key]
        if source.stat().st_size != entry['bytes'] or digest(source)!=entry['sha256']:
            raise SystemExit(f'cached archive hash/size mismatch: {key}')
        is_book='_orderbook.' in key
        columns=BOOK_COLUMNS if is_book else TRADE_COLUMNS
        try:
            with TemporaryDirectory(prefix='decode-',dir=root) as tmp:
                decoded=decoded_file(source,Path(tmp)/'data.parquet',pa,args.max_decoded_mib*1024**2)
                pf=pq.ParquetFile(decoded)
                try:
                    info={'schema':{f.name:str(f.type) for f in pf.schema_arrow},
                          'metadata_rows':pf.metadata.num_rows,'decoded_bytes':decoded.stat().st_size}
                    report['files'][key]=info
                    missing=set(columns)-set(pf.schema_arrow.names)
                    if missing:
                        raise ValueError(f'missing required columns: {sorted(missing)}')
                    rows=(row for batch in pf.iter_batches(batch_size=16384,columns=list(columns),use_threads=False)
                          for row in batch.to_pylist())
                    info['audit']=(audit_book if is_book else audit_trades)(rows,start,end)
                    if info['audit'].get('rows',0)!=info['metadata_rows']:
                        raise ValueError('row-count mismatch')
                finally:
                    pf.close()
        except Exception as exc:
            report['files'].setdefault(key,{})['error']=f'{type(exc).__name__}: {exc}'
    report['strict_probe_pass']=all(v.get('audit',{}).get('strict_probe_pass',False) and 'error' not in v
                                   for v in report['files'].values()) and len(report['files'])==2
    output=root/'probe_audit.json'
    output.write_text(json.dumps(report,indent=2),encoding='utf-8')
    print(json.dumps(report,indent=2))
    print('Local audit:',output)
    print('PASS: probe only' if report['strict_probe_pass'] else 'BLOCKED: inspect diagnostics; do not train or acquire holdout')
    return 0 if report['strict_probe_pass'] else 2

if __name__=='__main__':
    sys.exit(main())
