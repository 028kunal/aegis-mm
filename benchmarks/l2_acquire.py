"""Optional, bounded personal-research acquisition. No API key or trading access.
Do not distribute provider data or derived datasets/dashboard without permission.
"""
import argparse
import hashlib
import json
import os
from datetime import date, timedelta
from pathlib import Path
from urllib.parse import urlencode
from urllib.request import Request, urlopen

ROOT = Path(__file__).resolve().parents[1]
BASE = 'https://api.cryptohftdata.com/download'
START = date(2025,8,1)
VENUE = 'binance_spot'
SYMBOL = 'BTCUSDT'
SPLITS = {'probe': (0,1), 'calibration':(0,3), 'development':(3,5), 'holdout':(5,10)}
MAGIC = (b'PAR1', b'\x28\xb5\x2f\xfd')

def plan(stage):
    first,last = SPLITS[stage]
    hours = (20,) if stage=='probe' else range(24)
    return [f'{VENUE}/{START+timedelta(days=d)}/{h:02d}/{SYMBOL}_{kind}.parquet.zst'
            for d in range(first,last) for h in hours for kind in ('orderbook','trades')]

def digest(path):
    h=hashlib.sha256()
    with path.open('rb') as f:
        for block in iter(lambda:f.read(1024*1024),b''):
            h.update(block)
    return h.hexdigest()

def valid_header(path):
    with path.open('rb') as f:
        return f.read(4) in MAGIC

def fetch(url, dest, budget, opener=urlopen):
    """Cap actual streamed bytes, reject HTTP error payloads, atomic replace."""
    if budget <= 0:
        raise ValueError('download budget exhausted')
    dest.parent.mkdir(parents=True,exist_ok=True)
    part=dest.with_name(dest.name+'.part')
    total=0
    try:
        with opener(Request(url,headers={'User-Agent':'AEGIS-MM research/1.0'}),timeout=45) as response:
            length=response.headers.get('Content-Length')
            if length is not None and int(length)>budget:
                raise ValueError('content-length exceeds remaining disk budget')
            with part.open('wb') as out:
                for block in iter(lambda:response.read(1024*1024),b''):
                    total+=len(block)
                    if total>budget:
                        raise ValueError('stream exceeds remaining disk budget')
                    out.write(block)
            if length is not None and total!=int(length):
                raise ValueError('truncated response')
        if not valid_header(part):
            raise ValueError('not Parquet or Zstandard; inspect provider response')
        os.replace(part,dest)
        return total
    finally:
        part.unlink(missing_ok=True)

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--stage',choices=SPLITS,default='probe')
    p.add_argument('--max-mib',type=int,default=256)
    p.add_argument('--accept-personal-research-terms',action='store_true')
    args=p.parse_args()
    if not args.accept_personal_research_terms:
        p.error('Read https://www.cryptohftdata.com/terms and explicitly accept personal research terms.')
    if args.max_mib<1:
        p.error('positive disk cap required')
    root=ROOT/'data'/'raw'/'crypto_l2'
    root.mkdir(parents=True,exist_ok=True)
    manifest=root/'manifest.json'
    records=json.loads(manifest.read_text(encoding='utf-8')) if manifest.exists() else {}
    total=sum(f.stat().st_size for f in root.rglob('*.parquet.zst') if f.is_file())
    limit=args.max_mib*1024*1024
    if total>limit:
        raise SystemExit('Existing files exceed configured cap.')
    # Full holdout acquisition deliberately gated by separate stage; no peek during development.
    for key in plan(args.stage):
        dest=root/key
        url=BASE+'?'+urlencode({'file':key})
        if dest.exists():
            if key not in records or not valid_header(dest) or records[key]['sha256']!=digest(dest):
                raise SystemExit(f'Unverified or changed cache: {key}; move it aside and retry.')
        else:
            print(f'Downloading {key}',flush=True)
            size=fetch(url,dest,limit-total)
            total+=size
            records[key]={'url':url,'bytes':size,'sha256':digest(dest)}
            tmp=manifest.with_suffix('.tmp')
            tmp.write_text(json.dumps(records,indent=2,sort_keys=True),encoding='utf-8')
            os.replace(tmp,manifest)
        print(f'VERIFIED HEADER + HASH {key}: {records[key]["bytes"]:,} bytes',flush=True)
    print(f'Stage {args.stage}: {len(plan(args.stage))} files; total cached {total:,} bytes')
    print('File signature only: Parquet schema, row completeness, exchange sequence and coverage NOT yet verified.')
    print('Local manifest:',manifest)

if __name__=='__main__':
    main()
