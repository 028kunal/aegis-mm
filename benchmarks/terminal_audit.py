"""Repeat frozen quote-value comparison and audit realized/open PnL; no tuning."""
import json
import platform
import sys
from dataclasses import asdict
from quote_value_replay import ROOT, SYMBOLS, load_more, evaluate
from aegis_mm.historical import ReplayConfig
from aegis_mm.matched import matched_config
from aegis_mm.ledger import MONEY_SCALE


def main():
    c=matched_config(ReplayConfig())
    runs=[r for symbol in SYMBOLS for r in evaluate(symbol,load_more(symbol),c)]
    if not runs: raise ValueError('no evaluation windows')
    for r in runs:
        t=r['terminal']; f=r['financial']; scale=MONEY_SCALE*100
        if t['realized_gross_units']+t['open_gross_units']-t['fees_units']!=f['pnl_units']:
            raise AssertionError('PnL audit mismatch')
        if t['bought']+t['sold']!=f['volume'] or t['bought']-t['sold']!=f['final_position']:
            raise AssertionError('inventory audit mismatch')
        if r['strategy']=='empirical_quote_value':
            flat=t['flat_pnl_estimate_units']
            print(f"AUDIT {r['symbol']} {r['window']}: bought={t['bought']} sold={t['sold']} paired_shares={t['closed_pairs']} realized_gross_USD={t['realized_gross_units']/scale:.4f} open_gross_USD={t['open_gross_units']/scale:.4f} net_USD={r['pnl_usd']:.4f} flat_estimate_USD={flat/scale if flat is not None else 'N/A'} status={t['flat_estimate_status']}",flush=True)
    report={'classification':'repeated exploratory same-day diagnostic; no untouched holdout claim','model':'timed strict-through hypothetical executions; terminal BBO close estimate only','refresh_ns':100_000_000,'config':asdict(c),'python':sys.version,'platform':platform.platform(),'runs':runs}
    path=ROOT/'results'/'historical_terminal_audit.json'
    path.parent.mkdir(parents=True,exist_ok=True)
    temp=path.with_suffix('.tmp'); temp.write_text(json.dumps(report,indent=2,allow_nan=False)+'\n',encoding='utf-8'); temp.replace(path)
    print('Report:',path)

if __name__=='__main__': main()
