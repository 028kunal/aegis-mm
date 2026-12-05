"""Matched-size diagnostics on already inspected historical windows; no tuning."""
import argparse
import json
import platform
import sys
from dataclasses import asdict, replace
from pathlib import Path
from edge_replay import ROOT, SYMBOLS, EXPECTED, PREFIX, load
from aegis_mm.historical import ReplayConfig
from aegis_mm.edge_replay import replay_timed
from aegis_mm.matched import NAMES, matched_factory, matched_config, normalized
from aegis_mm.ledger import MONEY_SCALE


def evaluate(symbol, events, config):
    out = []
    for window, chunk in (('development', events[:PREFIX]), ('chronological_suffix', events[PREFIX:])):
        if len(chunk) < 1000:
            raise ValueError(f'{symbol} {window}: fewer than 1000 rows')
        tape = tuple(replace(e, market=replace(e.market, sequence=i)) for i, e in enumerate(chunk))
        for name in NAMES:
            r = replay_timed(tape, matched_factory(name, config.fees.maker_bps, config.risk.max_price_distance_ticks), config)
            f = r.financial
            if f.max_abs_position > config.position_limit:
                raise AssertionError('position violation')
            scale = MONEY_SCALE * 100
            out.append({'symbol': symbol, 'window': window, 'strategy': name,
                        'archive_sha256': EXPECTED[symbol], 'refresh_ns': 100_000_000,
                        'rows': f.rows, **asdict(r), 'pnl_usd': f.pnl_units / scale,
                        'gross_usd': (f.pnl_units + f.fees_units) / scale,
                        'fees_usd': f.fees_units / scale, 'drawdown_usd': f.max_drawdown_units / scale,
                        'active_event_fraction': r.active_quote_events / f.rows,
                        'net_usd_per_share': normalized(f.pnl_units / scale, f.volume)})
            x = out[-1]
            print(f'{symbol} {window:21} {name:16} net={x["pnl_usd"]:8.2f} gross={x["gross_usd"]:8.2f} DD={x["drawdown_usd"]:7.2f} vol={f.volume:5} net/share={x["net_usd_per_share"] if f.volume else "N/A"} pos={f.max_abs_position} halt={f.halt_reason}', flush=True)
    return out


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, default=ROOT/'results'/'historical_matched.json')
    args = parser.parse_args()
    protected = {'historical_replay.json','historical_cost_aware.json','historical_edge_diagnostic.json','holdout.json','performance.json'}
    if args.output.name in protected:
        parser.error('cannot overwrite earlier evidence')
    c = matched_config(ReplayConfig())
    runs = [r for symbol in SYMBOLS for r in evaluate(symbol, load(symbol), c)]
    report = {'classification': 'post-selection diagnostic on already inspected windows; NOT fresh holdout',
              'model': 'timed strict-through hypothetical fills; 100ms refresh, 1ms activation, synchronous cancellations',
              'config': asdict(c), 'python': sys.version, 'platform': platform.platform(), 'runs': runs}
    args.output.parent.mkdir(parents=True, exist_ok=True)
    tmp = args.output.with_suffix('.tmp')
    tmp.write_text(json.dumps(report, indent=2, allow_nan=False)+'\n', encoding='utf-8')
    tmp.replace(args.output)
    print('Report:', args.output)

if __name__ == '__main__':
    main()
