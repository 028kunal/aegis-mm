"""Local-only, read-only reconciliation of the expanded calibration report (no replay)."""
import argparse
import hashlib
import html
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
UNITS = 10**20
NAMES = ('no_trade', 'fixed_bbo', 'inventory_rank', 'passive_cycle', 'cycle_discount_1bps', 'cycle_discount_2bps', 'cycle_discount_3bps')
DAYS = tuple(f'2026-11-0{d}' for d in (1, 2, 3))
HOURS = {f'{d}T{h:02}:00:00+00:00' for d in DAYS for h in range(24)}


def require(condition, message):
    if not condition:
        raise ValueError(message)


def digest(path):
    with path.open('rb') as f:
        return hashlib.file_digest(f, 'sha256').hexdigest()


def payload_hash(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(',', ':'), allow_nan=False).encode()).hexdigest()


def signature(repo):
    paths = sorted((repo/'src'/'aegis_mm').glob('*.py')) + sorted((repo/'benchmarks').glob('l2*.py'))
    return hashlib.sha256(''.join(p.name+digest(p) for p in paths).encode()).hexdigest()


def read(path):
    return json.loads(path.read_text(encoding='utf-8'))


def reconcile(report):
    """Recompute all summary fields and gates from integer session records."""
    sessions, exclusions = report['sessions'], report['excluded']
    hours = [s['hour'] for s in sessions] + [e['hour'] for e in exclusions]
    require(len(hours)==len(HOURS) and set(hours)==HOURS, 'missing, duplicate or unexpected planned hours')
    require(bool(sessions), 'no accepted sessions')
    coverage = {d:sum(s['hour'].startswith(d) for s in sessions) for d in DAYS}
    require(coverage==report['coverage'], 'coverage mismatch')
    by_name = {n:[] for n in NAMES}
    for s in sessions:
        rows=s['results']
        require(len(rows)==len(NAMES) and {r['strategy'] for r in rows}==set(NAMES), 'unmatched strategy rows')
        for r in rows:
            for k in ('marked_units','realized_gross_units','unrealized_units','maker_fee_units','liquidation_fee_units','buy_atoms','sell_atoms','paired_atoms','terminal_position_atoms','remaining_liquidation_atoms','max_position_atoms','max_drawdown_units','ambiguous_orders'):
                require(type(r[k]) is int, 'noninteger accounting field '+k)
            require(r['liquidated_units'] is None or type(r['liquidated_units']) is int, 'invalid liquidated amount')
            require(min(r[k] for k in ('maker_fee_units','liquidation_fee_units','buy_atoms','sell_atoms','paired_atoms','terminal_position_atoms','remaining_liquidation_atoms','max_position_atoms','max_drawdown_units','ambiguous_orders'))>=0, 'negative quantity or fee')
            require(r['buy_atoms']-r['sell_atoms']==r['terminal_position_atoms'] and r['paired_atoms']==r['sell_atoms'], 'spot inventory mismatch')
            require(r['marked_units']==r['realized_gross_units']+r['unrealized_units']-r['maker_fee_units'], 'marked PnL mismatch')
            require((r['liquidated_units'] is None)==(r['remaining_liquidation_atoms']!=0), 'liquidation completeness mismatch')
            require(r['terminal_position_atoms']<=r['max_position_atoms']<=report['experiment']['config']['position_limit'], 'position limit mismatch')
            require(all(type(v) is int and v>=0 for v in r['counts'].values()), 'invalid count')
            if r['strategy']=='no_trade':
                require(all(r[k]==0 for k in ('marked_units','liquidated_units','realized_gross_units','maker_fee_units','buy_atoms','sell_atoms')) and r['counts'].get('fills',0)==0 and r['counts'].get('submitted',0)==0, 'nonzero no-trade baseline')
            by_name[r['strategy']].append((s['hour'][:10],r))
    summary={}; checks={}; daily_all={}
    for name, pairs in by_name.items():
        rows=[r for _,r in pairs]
        def add(k): return sum(r[k] for r in rows)
        complete=all(r['liquidated_units'] is not None for r in rows)
        total=add('liquidated_units') if complete else None
        daily={}
        for d in DAYS:
            rr=[r for day,r in pairs if day==d]
            daily[d]=sum(r['liquidated_units'] for r in rr) if rr and all(r['liquidated_units'] is not None for r in rr) else None
        daily_all[name]=daily
        fills=sum(r['counts'].get('fills',0) for r in rows)
        paired=add('paired_atoms'); bound=add('realized_gross_units')-add('maker_fee_units')
        summary[name]={'hours':len(rows),'liquidated_net_usdt':None if total is None else total/UNITS,'marked_net_usdt':add('marked_units')/UNITS,'realized_gross_usdt':add('realized_gross_units')/UNITS,'maker_fees_usdt':add('maker_fee_units')/UNITS,'liquidation_fees_usdt':add('liquidation_fee_units')/UNITS,'positive_hours':sum(r['liquidated_units'] is not None and r['liquidated_units']>0 for r in rows),'two_sided_hours':sum(r['paired_atoms']>0 for r in rows),'paired_btc':paired/10**8,'fills':fills,'quotes':sum(r['counts'].get('submitted',0) for r in rows),'halts':sum(r['halt'] is not None for r in rows),'ambiguous_orders':add('ambiguous_orders'),'incomplete_liquidations':sum(r['liquidated_units'] is None for r in rows),'max_drawdown_usdt':max(r['max_drawdown_units'] for r in rows)/UNITS,'max_position_btc':max(r['max_position_atoms'] for r in rows)/10**8}
        if name.startswith('cycle_discount_'):
            gates={'coverage_at_least_18_hours_each_day':all(v>=18 for v in coverage.values()),'positive_liquidated_net':total is not None and total>0,'positive_at_least_two_days':sum(v is not None and v>0 for v in daily.values())>=2,'paired_every_day':all(sum(r['paired_atoms'] for day,r in pairs if day==d)>0 for d in DAYS),'at_least_100_fill_events':fills>=100,'at_least_0_01_btc_paired':paired>=1_000_000,'positive_conservative_paired_net':bound>0,'no_halts_or_incomplete_liquidations':complete and not any(r['halt'] is not None for r in rows)}
            checks[name]={'checks':gates,'eligible':all(gates.values()),'daily_net_units':daily,'liquidated_net_units':total,'paired_net_lower_bound_units':bound,'paired_atoms':paired,'fill_events':fills}
    eligible=[n for n,c in checks.items() if c['eligible']]
    nomination=max(eligible,key=lambda n:(checks[n]['liquidated_net_units'],n)) if eligible else None
    require(summary==report['summary'], 'saved summary does not reconcile')
    require(checks==report['selection_checks'], 'saved candidate gates do not reconcile')
    require(nomination==report['calibration_nomination'], 'nomination mismatch')
    return summary, checks, daily_all, nomination


def verify_files(report, root, repo):
    exp=report['experiment']
    require(exp['schema']==1 and exp['code_sha256']==signature(repo), 'replay source signature mismatch')
    require(set(exp['hours'])==HOURS and len(exp['hours'])==72 and tuple(exp['names'])==NAMES, 'experiment identity mismatch')
    receipt_dir=root/'expanded_cycle_receipts'/payload_hash(exp)
    for s in report['sessions']:
        hour=s['hour']; identity=s['identity']
        receipt=read(receipt_dir/(hour[:10]+'_'+hour[11:13]+'.json'))
        require(identity['hour_utc']==hour and receipt['identity']==identity and receipt['experiment']==exp and receipt['result']==s and receipt['result_sha256']==payload_hash(s), 'receipt mismatch '+hour)
        for kind in ('orderbook','trades'):
            meta=identity['files'][kind]
            key=f'binance_spot/{hour[:10]}/{hour[11:13]}/BTCUSDT_{kind}.parquet'
            require(meta['key']==key and digest(root/key)==meta['sha256'], 'archive hash mismatch '+key)


def render(report, summary, checks, daily, nomination, report_sha):
    def esc(v): return html.escape(str(v))
    def fmt(v): return 'INCOMPLETE' if v is None else f'{v:,.6f}' if isinstance(v,float) else str(v)
    def table(headers, rows):
        return '<div class="scroll"><table><thead><tr>'+''.join('<th>'+esc(x)+'</th>' for x in headers)+'</tr></thead><tbody>'+''.join('<tr>'+''.join('<td>'+esc(fmt(v))+'</td>' for v in r)+'</tr>' for r in rows)+'</tbody></table></div>'
    summary_rows=[]
    for n,r in summary.items():
        summary_rows.append((n,r['liquidated_net_usdt'],r['realized_gross_usdt'],r['maker_fees_usdt'],r['liquidation_fees_usdt'],r['fills'],r['paired_btc'],r['positive_hours'],r['two_sided_hours'],r['max_drawdown_usdt'],r['max_position_btc'],r['halts'],r['ambiguous_orders'],r['incomplete_liquidations']))
    verdict='NO CANDIDATE QUALIFIED' if nomination is None else 'CALIBRATION NOMINATION: '+nomination
    parts=['<!doctype html><html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>AEGIS-MM | Local historical review</title><style>body{font:15px system-ui,sans-serif;margin:0;background:#111820;color:#e4eaf0}main{max-width:1500px;margin:auto;padding:32px}h1{font-size:32px;margin:8px 0}h2{font-size:20px;margin:32px 0 10px}p{max-width:1000px;line-height:1.6;color:#b8c8d8}.scroll{overflow:auto;border:1px solid #344250;border-radius:8px}table{border-collapse:collapse;width:100%;font-variant-numeric:tabular-nums;white-space:nowrap}th,td{padding:10px 12px;text-align:right;border-bottom:1px solid #344250}th{color:#b8c8d8;background:#1f2c38}th:first-child,td:first-child{text-align:left}strong{color:#f2bc7d}small{color:#a7b8c9;overflow-wrap:anywhere}</style><main>', '<small>AEGIS-MM / LOCAL RESEARCH ONLY / DO NOT REDISTRIBUTE</small><h1>Expanded historical calibration</h1><h2>'+esc(verdict)+'</h2>', '<p>Saved receipts, source signature, accepted archive hashes, summary and nomination reconciled. This is not an independent replay, a live result or proof of profitability. Capital resets hourly; ambiguous orders are counted, not proof of executable fills. Fees and latency are experimental assumptions.</p>', '<h2>Coverage</h2>',table(['UTC date','Accepted hours','Planned hours'],[(d,n,24) for d,n in report['coverage'].items()]),'<h2>Matched portfolio outcomes</h2>',table(['Strategy','Net USDT','Realized gross','Maker fees','Exit fees','Fills','Paired BTC','Positive hours','Paired hours','Max drawdown','Max BTC','Halts','Ambiguous orders','Incomplete exits'],summary_rows),'<h2>Daily liquidated PnL (USDT)</h2>',table(['Strategy',*DAYS],[(n,*(None if v is None else v/UNITS for v in daily[n].values())) for n in NAMES]),'<h2>Candidate gates</h2>',table(['Gate',*checks],[(k,*('PASS' if c['checks'][k] else 'FAIL' for c in checks.values())) for k in next(iter(checks.values()))['checks']]),'<h2>Excluded data</h2>',table(['UTC hour','Reason'],[(e['hour'],e['reason']) for e in report['excluded']]),'<p>Untouched holdout and live venue execution are not verified by this report. Do not promote a rejected candidate.</p><small>Saved report SHA-256: '+esc(report_sha)+'</small></main></html>']
    return ''.join(parts)


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--accept-personal-research-terms',action='store_true')
    a=p.parse_args()
    if not a.accept_personal_research_terms:p.error('local personal research only; accept the provider terms')
    root=ROOT/'data'/'raw'/'crypto_l2'; source=root/'expanded_cycle_calibration_screen.json'
    report=read(source); summary,checks,daily,nomination=reconcile(report); verify_files(report,root,ROOT)
    output=root/'local_calibration_review.html'; temporary=output.with_suffix('.tmp')
    temporary.write_text(render(report,summary,checks,daily,nomination,digest(source)),encoding='utf-8');temporary.replace(output)
    print('PASS: local report, source, receipts and accepted archives reconcile; not a fresh replay')
    print('Nomination:',nomination or 'NONE');print('Local-only HTML:',output)

if __name__=='__main__': main()
