"""Frozen empirical quote scoring experiment; historical diagnostics, not live performance."""
import argparse, io, json, platform, sys
from dataclasses import asdict, replace
from pathlib import Path
from zipfile import ZipFile
from historical_replay import ROOT, filename, members, sha256, MAX_ARCHIVE
from edge_replay import SYMBOLS, EXPECTED, PREFIX
from aegis_mm.historical import read_events, ReplayConfig
from aegis_mm.edge_replay import replay_timed
from aegis_mm.quote_value import calibrate, EmpiricalQuoteValue
from aegis_mm.matched import NAMES, matched_config, matched_factory
from aegis_mm.ledger import MONEY_SCALE


def load_more(symbol):
    p=ROOT/'data'/'raw'/filename(symbol)
    if p.stat().st_size>MAX_ARCHIVE or sha256(p)!=EXPECTED[symbol]: raise ValueError('archive mismatch')
    with ZipFile(p) as z:
        m,b=members(z,symbol)
        with z.open(m) as mf,z.open(b) as bf:
            return tuple(read_events(io.TextIOWrapper(mf,encoding='ascii'),io.TextIOWrapper(bf,encoding='ascii'),3*PREFIX))


def evaluate(symbol, events, c):
    scores=calibrate(events[:PREFIX],fee_bps=c.fees.maker_bps,latency_ns=c.latency_ns,collar=c.risk.max_price_distance_ticks)
    rows=[]
    for window,chunk in [('reused_diagnostic',events[PREFIX:2*PREFIX]),('previously_unused_same_day',events[2*PREFIX:3*PREFIX])]:
        if len(chunk)<1000:
            print(f'{symbol} {window}: insufficient rows ({len(chunk)})',flush=True); continue
        tape=tuple(replace(e,market=replace(e.market,sequence=i)) for i,e in enumerate(chunk))
        factories={n:lambda n=n:matched_factory(n,c.fees.maker_bps,c.risk.max_price_distance_ticks) for n in NAMES}
        factories['empirical_quote_value']=lambda:EmpiricalQuoteValue(scores,collar=c.risk.max_price_distance_ticks)
        for n,factory in factories.items():
            r=replay_timed(tape,factory(),c); f=r.financial; scale=MONEY_SCALE*100
            if f.max_abs_position>c.position_limit: raise AssertionError('position invariant')
            x={'symbol':symbol,'window':window,'strategy':n,'archive_sha256':EXPECTED[symbol],**asdict(r),'pnl_usd':f.pnl_units/scale,'gross_usd':(f.pnl_units+f.fees_units)/scale,'fees_usd':f.fees_units/scale,'drawdown_usd':f.max_drawdown_units/scale,'active_fraction':r.active_quote_events/f.rows,'net_per_share':f.pnl_units/scale/f.volume if f.volume else None}
            rows.append(x); print(f'{symbol} {window:26} {n:21} net={x["pnl_usd"]:8.2f} gross={x["gross_usd"]:8.2f} vol={f.volume:5} active={x["active_fraction"]:6.1%} pos={f.max_abs_position} halt={f.halt_reason}',flush=True)
    print(f'{symbol}: calibration cells={len(scores)}, positive supported cells={sum(s.net_units>0 and s.fills>=5 and s.opportunities>=30 for s in scores.values())}',flush=True)
    return rows


def main():
    p=argparse.ArgumentParser(description=__doc__); p.add_argument('--output',type=Path,default=ROOT/'results'/'historical_quote_value.json'); a=p.parse_args()
    if a.output.name!='historical_quote_value.json': p.error('use separate quote-value report filename')
    c=matched_config(ReplayConfig()); runs=[r for s in SYMBOLS for r in evaluate(s,load_more(s),c)]
    if not runs: raise ValueError('no evaluation windows')
    report={'classification':'exploratory model selected after earlier diagnostics; same-day suffix if available; no claim of independent market generalization','training_rows_per_symbol':PREFIX,'refresh_ns':100_000_000,'config':asdict(c),'python':sys.version,'platform':platform.platform(),'runs':runs}
    a.output.parent.mkdir(parents=True,exist_ok=True); tmp=a.output.with_suffix('.tmp'); tmp.write_text(json.dumps(report,indent=2,allow_nan=False)+'\n',encoding='utf-8'); tmp.replace(a.output); print('Report:',a.output)

if __name__=='__main__': main()
