"""Fixed 72-hour calibration screen. No development/holdout data or parameter search."""
from collections import defaultdict
from datetime import datetime
from .l2_multiday import plan
from .l2_cycle import NAMES, POLICIES

MIN_HOURS_PER_DAY = 18
# Exact stream/coverage errors only; programming errors, I/O and risk failures are not exclusions.
DATA_ERRORS = frozenset(('invalid trade continuity','empty trade stream','invalid book message/time',
    'invalid depth row','invalid noop','discontinuous or conflicting snapshot','missing initial snapshot',
    'reversed update range','stale update after anchor','exchange sequence gap','empty depth',
    'no anchored updates','crossed depth','incomplete hourly edge coverage','invalid coverage clock'))


def check_session(session, dt):
    if session['hour'] != dt.isoformat(): raise ValueError('session hour mismatch')
    rows=session['results']
    if len(rows)!=len(NAMES) or {r['strategy'] for r in rows}!=set(NAMES): raise ValueError('incomplete matched strategy set')
    for r in rows:
        for key in ('paired_atoms','maker_fee_units','realized_gross_units'):
            if type(r[key]) is not int: raise ValueError('invalid accounting receipt')
        if r['paired_atoms']<0 or r['maker_fee_units']<0 or (r['liquidated_units'] is not None and type(r['liquidated_units']) is not int): raise ValueError('invalid accounting receipt')
        if type(r['counts'].get('fills',0)) is not int or r['counts'].get('fills',0)<0: raise ValueError('invalid fill count')
        if r['strategy']=='no_trade' and (r['liquidated_units']!=0 or r['paired_atoms']!=0 or r['maker_fee_units']!=0 or r['counts'].get('fills',0)!=0 or r['realized_gross_units']!=0): raise ValueError('invalid no-trade baseline')


def assess(sessions, exclusions):
    """All planned slots must be accepted or explicitly excluded for data integrity.
    Original seven candidate gates unchanged, plus a coverage floor. Hourly capital resets.
    """
    expected={d.isoformat():d for d in plan('full')}
    seen=set(); by_day=defaultdict(list)
    for s in sessions:
        h=s['hour']
        if h not in expected or h in seen: raise ValueError('unexpected or duplicate accepted hour')
        check_session(s,expected[h]); seen.add(h); by_day[h[:10]].append(s)
    for e in exclusions:
        h=e['hour']
        if h not in expected or h in seen or e['reason'] not in DATA_ERRORS|{'http_404'}: raise ValueError('invalid exclusion')
        seen.add(h)
    if seen!=set(expected): raise ValueError('incomplete 72-hour accounting')
    days=sorted({h[:10] for h in expected}); coverage={d:len(by_day[d]) for d in days}
    enough=all(n>=MIN_HOURS_PER_DAY for n in coverage.values())
    checks={}
    for name in POLICIES:
        rr={d:[next(r for r in s['results'] if r['strategy']==name) for s in by_day[d]] for d in days}
        rows=[r for day in days for r in rr[day]]
        complete=bool(rows) and all(r['liquidated_units'] is not None for r in rows)
        daily={d:sum(r['liquidated_units'] for r in rr[d]) if rr[d] and all(r['liquidated_units'] is not None for r in rr[d]) else None for d in days}
        total=sum(r['liquidated_units'] for r in rows) if complete else None
        paired=sum(r['paired_atoms'] for r in rows); fills=sum(r['counts'].get('fills',0) for r in rows)
        bound=sum(r['realized_gross_units']-r['maker_fee_units'] for r in rows)
        gates={'coverage_at_least_18_hours_each_day':enough,'positive_liquidated_net':total is not None and total>0,
               'positive_at_least_two_days':sum(v is not None and v>0 for v in daily.values())>=2,
               'paired_every_day':all(sum(r['paired_atoms'] for r in rr[d])>0 for d in days),
               'at_least_100_fill_events':fills>=100,'at_least_0_01_btc_paired':paired>=1_000_000,
               'positive_conservative_paired_net':bound>0,
               'no_halts_or_incomplete_liquidations':complete and not any(r['halt'] is not None for r in rows)}
        checks[name]={'checks':gates,'eligible':all(gates.values()),'daily_net_units':daily,'liquidated_net_units':total,'paired_net_lower_bound_units':bound,'paired_atoms':paired,'fill_events':fills}
    eligible=[n for n,v in checks.items() if v['eligible']]
    return coverage,checks,max(eligible,key=lambda n:(checks[n]['liquidated_net_units'],n)) if eligible else None
