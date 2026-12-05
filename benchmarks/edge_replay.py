"""Frozen diagnostic: same execution rules across strategies, disjoint chronological suffix."""
import argparse, io, json, platform, sys
from dataclasses import asdict, replace
from pathlib import Path
from zipfile import ZipFile
from historical_replay import ROOT, SYMBOLS, filename, members, sha256, MAX_ARCHIVE
from aegis_mm.historical import read_events, ReplayConfig
from aegis_mm.edge_replay import replay_timed
from aegis_mm.edge_strategy import SelectiveEdge
from aegis_mm.cost_aware import AegisCostAware, CostAware, CostPolicy
from aegis_mm.simulator import FixedSpread
from aegis_mm.strategy import InventoryAware
from aegis_mm.ledger import MONEY_SCALE

PREFIX=30000
EXPECTED={'AAPL':'b50994786f2996ae3c349d6b11a07b412c981a417a17ece44f068f9e12e45058','AMZN':'60f646b628ef73edd37aacde208c992c2454a0012c437a191a0d9cf20b84fd10'}

def load(symbol):
    path=ROOT/'data'/'raw'/filename(symbol)
    if path.stat().st_size>MAX_ARCHIVE or sha256(path)!=EXPECTED[symbol]: raise ValueError(f'unexpected archive for {symbol}')
    with ZipFile(path) as z:
        m,b=members(z,symbol)
        with z.open(m) as mf,z.open(b) as bf:
            return tuple(read_events(io.TextIOWrapper(mf,encoding='ascii'),io.TextIOWrapper(bf,encoding='ascii'),2*PREFIX))

def main():
    p=argparse.ArgumentParser(description=__doc__); p.add_argument('--output',type=Path,default=ROOT/'results'/'historical_edge_diagnostic.json'); a=p.parse_args()
    if a.output.resolve() in {(ROOT/'results'/n).resolve() for n in ('historical_replay.json','historical_cost_aware.json','holdout.json','performance.json')}: p.error('cannot overwrite earlier evidence')
    c=ReplayConfig(); policy=CostPolicy(maker_bps=c.fees.maker_bps,price_collar_ticks=c.risk.max_price_distance_ticks)
    factories={'fixed_cost':lambda:CostAware(FixedSpread(),policy),'inventory_cost':lambda:CostAware(InventoryAware(),policy),'aegis_cost':lambda:AegisCostAware(policy),'selective_edge':lambda:SelectiveEdge(replace(policy,allow_reducing_exception=False))}
    reports=[]
    for symbol in SYMBOLS:
        all_events=load(symbol)
        if len(all_events)<PREFIX: raise ValueError('development prefix missing')
        for name,window in [('development',all_events[:PREFIX]),('chronological_suffix',all_events[PREFIX:])]:
            if len(window)<1000:
                print(f'{symbol} {name}: insufficient rows ({len(window)})',flush=True); reports.append({'symbol':symbol,'window':name,'rows':len(window),'status':'insufficient'}); continue
            events=tuple(replace(e,market=replace(e.market,sequence=i)) for i,e in enumerate(window))
            # No tuning or model selection between windows; sensitivity only on development.
            for ns in ((10_000_000,100_000_000,1_000_000_000) if name=='development' else (100_000_000,)):
                for strategy,factory in factories.items():
                    r=replay_timed(events,factory(),c,refresh_ns=ns); f=r.financial
                    usd=MONEY_SCALE*100
                    row={'symbol':symbol,'window':name,'rows':f.rows,'archive_sha256':EXPECTED[symbol],'refresh_ns':ns,'strategy':strategy,**asdict(r),'pnl_usd':f.pnl_units/usd,'gross_usd':(f.pnl_units+f.fees_units)/usd,'fees_usd':f.fees_units/usd,'drawdown_usd':f.max_drawdown_units/usd,'active_event_fraction':r.active_quote_events/f.rows,'market_volume_fraction':f.volume/max(1,r.visible_volume)}
                    reports.append(row)
                    print(f'{symbol} {name:20} {ns/1e6:5.0f}ms {strategy:16} pnl={row["pnl_usd"]:9.2f} gross={row["gross_usd"]:9.2f} fees={row["fees_usd"]:7.2f} DD={row["drawdown_usd"]:7.2f} vol={f.volume:5} active={row["active_event_fraction"]:6.1%} pos={f.max_abs_position:2} halt={f.halt_reason}',flush=True)
    report={'classification':'development sensitivity and predeclared chronological suffix; same date, not independent market sample','model':'timed strict-through hypothetical fills; synchronous cancellations; no market impact','config':asdict(c),'primary_refresh_ns':100_000_000,'python':sys.version,'platform':platform.platform(),'runs':reports}
    a.output.parent.mkdir(parents=True,exist_ok=True); a.output.write_text(json.dumps(report,indent=2)+'\n',encoding='utf-8'); print('Report:',a.output)
if __name__=='__main__': main()
