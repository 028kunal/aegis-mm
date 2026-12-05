"""Diagnostic replay on the SAME development prefixes; never overwrite v1 evidence."""
import argparse
from dataclasses import asdict
import io
import json
from pathlib import Path
import platform
import sys
from time import perf_counter
from zipfile import ZipFile

from historical_replay import ROOT, BASE, SYMBOLS, filename, members, sha256, MAX_ARCHIVE
from aegis_mm.historical import read_events, replay, ReplayConfig
from aegis_mm.ledger import FeeSchedule, MONEY_SCALE
from aegis_mm.simulator import FixedSpread
from aegis_mm.strategy import InventoryAware, AdaptiveMarketMaker, StrategyConfig
from aegis_mm.cost_aware import CostAware, CostPolicy, AegisCostAware


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--rows',type=int,default=30000)
    p.add_argument('--latency-ns',type=int,default=1000000)
    p.add_argument('--maker-bps',type=int,default=1)
    p.add_argument('--output',type=Path,default=ROOT/'results'/'historical_cost_aware.json')
    a=p.parse_args()
    if a.rows<2: p.error('at least two rows required')
    if a.output.resolve()==(ROOT/'results'/'historical_replay.json').resolve():
        p.error('original baseline is immutable; choose a separate output')
    c=ReplayConfig(latency_ns=a.latency_ns,fees=FeeSchedule(a.maker_bps,1))
    cfg=StrategyConfig(position_limit=c.position_limit,max_order_size=c.max_order_size)
    policy=CostPolicy(maker_bps=a.maker_bps,price_collar_ticks=c.risk.max_price_distance_ticks)
    factories=(('FixedSpread',FixedSpread),('InventoryAware',lambda:InventoryAware(cfg)),
               ('AdaptiveMarketMaker',lambda:AdaptiveMarketMaker(cfg)),
               ('FixedSpread+Cost',lambda:CostAware(FixedSpread(),policy)),
               ('InventoryAware+Cost',lambda:CostAware(InventoryAware(cfg),policy)),
               ('AEGIS-CostAware',lambda:AegisCostAware(policy,cfg)))
    datasets=[]
    for symbol in SYMBOLS:
        path=ROOT/'data'/'raw'/filename(symbol)
        if path.stat().st_size>MAX_ARCHIVE: raise ValueError('archive too large')
        with ZipFile(path) as z:
            m,b=members(z,symbol)
            with z.open(m) as mf,z.open(b) as bf:
                events=tuple(read_events(io.TextIOWrapper(mf,encoding='ascii'),io.TextIOWrapper(bf,encoding='ascii'),a.rows))
        if len(events)!=a.rows: raise ValueError('insufficient historical rows')
        rows=[]
        for name,factory in factories:
            t=perf_counter(); r=replay(events,factory(),c); elapsed=perf_counter()-t
            row=asdict(r)|{'strategy':name,'elapsed_s':elapsed,'pnl_usd':r.pnl_units/MONEY_SCALE/100,
                          'fees_usd':r.fees_units/MONEY_SCALE/100,
                          'gross_pnl_usd':(r.pnl_units+r.fees_units)/MONEY_SCALE/100,
                          'max_drawdown_usd':r.max_drawdown_units/MONEY_SCALE/100}
            rows.append(row)
            print(f'{symbol} {name:22} pnl={row["pnl_usd"]:9.2f} gross={row["gross_pnl_usd"]:9.2f} fees={row["fees_usd"]:8.2f} DD={row["max_drawdown_usd"]:8.2f} volume={r.volume:5} pos={r.max_abs_position:2} halt={r.halt_reason}',flush=True)
        datasets.append({'symbol':symbol,'source_url':BASE+filename(symbol),'archive_sha256':sha256(path),'rows':len(events),'results':rows})
    report={'classification':'development diagnostic, not independent holdout','model':'L1 strict-through, one-event quote lifetime, hypothetical fills only',
            'latency_ns':a.latency_ns,'maker_bps':a.maker_bps,'policy':asdict(policy),'python':sys.version,'platform':platform.platform(),'datasets':datasets}
    a.output.parent.mkdir(parents=True,exist_ok=True)
    a.output.write_text(json.dumps(report,indent=2)+'\n',encoding='utf-8')
    print('Report:',a.output)

if __name__=='__main__': main()
