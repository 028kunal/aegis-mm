"""Download official LOBSTER samples optionally and replay a bounded prefix."""
import argparse
import hashlib
import io
import json
from dataclasses import asdict, replace
from pathlib import Path
import platform
import sys
from time import perf_counter
from urllib.request import urlopen, Request
from zipfile import ZipFile

from aegis_mm.historical import read_events, replay, ReplayConfig
from aegis_mm.ledger import FeeSchedule, MONEY_SCALE
from aegis_mm.simulator import FixedSpread
from aegis_mm.strategy import InventoryAware, AdaptiveMarketMaker, StrategyConfig

ROOT = Path(__file__).resolve().parents[1]
BASE = 'https://php.lobsterdata.com/info/sample/'
SYMBOLS = ('AAPL','AMZN')
MAX_ARCHIVE = 20 * 1024 * 1024
MAX_MEMBER = 300 * 1024 * 1024


def filename(symbol):
    return f'LOBSTER_SampleFile_{symbol}_2012-06-21_1.zip'


def acquire(symbol):
    path = ROOT/'data'/'raw'/filename(symbol)
    path.parent.mkdir(parents=True,exist_ok=True)
    if path.exists(): return path
    temp = path.with_suffix('.part')
    try:
        with urlopen(Request(BASE+path.name,headers={'User-Agent':'AEGIS-MM academic sample replay'}),timeout=30) as response, temp.open('wb') as output:
            total = 0
            while chunk := response.read(65536):
                total += len(chunk)
                if total > MAX_ARCHIVE: raise ValueError('archive size limit exceeded')
                output.write(chunk)
        with ZipFile(temp) as z:
            members(z,symbol)
        temp.replace(path)
        return path
    finally:
        temp.unlink(missing_ok=True)


def members(z,symbol):
    found = []
    for role in ('message','orderbook'):
        suffix = f'{symbol}_2012-06-21_34200000_57600000_{role}_1.csv'
        matches = [x for x in z.infolist() if Path(x.filename).name == suffix]
        if len(matches)!=1 or not 0 < matches[0].file_size <= MAX_MEMBER:
            raise ValueError(f'expected one bounded {role} CSV for {symbol}')
        found.append(matches[0])
    return found


def sha256(path):
    h=hashlib.sha256()
    with path.open('rb') as f:
        for chunk in iter(lambda:f.read(65536),b''): h.update(chunk)
    return h.hexdigest()


def run(symbol, path, limit, latency_ns, maker_bps):
    if path.stat().st_size > MAX_ARCHIVE: raise ValueError('archive too large')
    with ZipFile(path) as z:
        m,b = members(z,symbol)
        with z.open(m) as mf,z.open(b) as bf:
            events=tuple(read_events(io.TextIOWrapper(mf,encoding='ascii'),io.TextIOWrapper(bf,encoding='ascii'),limit))
    c=ReplayConfig(latency_ns=latency_ns,fees=FeeSchedule(maker_bps,1))
    cfg=StrategyConfig(position_limit=c.position_limit,max_order_size=c.max_order_size,
                       fee_buffer_ticks=0)
    results=[]
    for factory in (FixedSpread,lambda:InventoryAware(cfg),lambda:AdaptiveMarketMaker(cfg)):
        strategy=factory(); t=perf_counter(); r=replay(events,strategy,c); elapsed=perf_counter()-t
        record=asdict(r)|{'strategy':type(strategy).__name__,'elapsed_s':elapsed,'pnl_usd':r.pnl_units/MONEY_SCALE/100,'max_drawdown_usd':r.max_drawdown_units/MONEY_SCALE/100}
        results.append(record)
        print(f'{symbol} {record["strategy"]:20} rows={r.rows} fills={r.fills} volume={r.volume} pnl_USD={record["pnl_usd"]:.4f} maxDD_USD={record["max_drawdown_usd"]:.4f} max_position={r.max_abs_position} halt={r.halt_reason}',flush=True)
    return {'symbol':symbol,'date':'2012-06-21','level':1,'source_url':BASE+filename(symbol),
            'archive_sha256':sha256(path),'archive_bytes':path.stat().st_size,
            'members':[m.filename,b.filename],'prefix_limit':limit,'results':results}


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--download',action='store_true')
    p.add_argument('--rows',type=int,default=30000)
    p.add_argument('--latency-ns',type=int,default=1_000_000)
    p.add_argument('--maker-bps',type=int,default=1)
    p.add_argument('--symbols',nargs='+',choices=SYMBOLS,default=list(SYMBOLS))
    p.add_argument('--output',type=Path,default=ROOT/'results'/'historical_replay.json')
    a=p.parse_args()
    if a.rows<2: p.error('at least two rows required')
    reports=[]
    for symbol in dict.fromkeys(a.symbols):
        path=acquire(symbol) if a.download else ROOT/'data'/'raw'/filename(symbol)
        reports.append(run(symbol,path,a.rows,a.latency_ns,a.maker_bps))
    report={'model':'L1 strict-through, one-event quote lifetime, hypothetical fills only',
            'selection':'first N aligned rows per symbol, no performance-based selection',
            'latency_ns':a.latency_ns,'maker_bps':a.maker_bps,'tick_usd':0.01,
            'python':sys.version,'platform':platform.platform(),'datasets':reports}
    a.output.parent.mkdir(parents=True,exist_ok=True)
    a.output.write_text(json.dumps(report,indent=2)+'\n',encoding='utf-8')
    print('Report:',a.output)

if __name__=='__main__': main()
