"""Reviewer scorecard: reconcile saved evidence, never infer live profitability."""
import hashlib
import json
import math
from statistics import mean
from .evaluation import PRIMARY, HOLDOUT_SEEDS, STRESS_SEEDS, paired_cluster_interval
from .profiling import CONFIRMATION_SEEDS
from .market_tape import Regime

REGIMES = tuple(r.value for r in Regime)
CANDIDATE = 'aegis_cost'


def close(a, b):
    return (type(a) in (int, float) and type(b) in (int, float)
            and math.isfinite(a) and math.isfinite(b)
            and math.isclose(a, b, rel_tol=1e-10, abs_tol=1e-7))


def require(condition, message):
    if not condition:
        raise ValueError(message)


def metric_check(rows, summary):
    """Independent arithmetic for the headline fields, not the report summarizer."""
    require(bool(rows), 'empty group')
    for r in rows:
        require(type(r['max_position']) is int and 0 <= r['max_position'] <= 50,
                'position outside configured limit')
        require(type(r['steps']) is int and r['steps'] > 0 and 0 <= r['quote_steps'] <= r['steps'], 'invalid quote participation')
        require(r['drawdown'] >= 0 and r['volume'] >= 0 and 0 <= r['informed_volume'] <= r['volume'] and r['fees'] >= 0, 'invalid economic fields')
        if 'gross_pnl' in r:
            require(close(r['gross_pnl'] - r['fees'], r['pnl']), 'gross/net mismatch')
    computed = {'runs': len(rows), 'mean_pnl': mean(r['pnl'] for r in rows),
        'mean_drawdown': mean(r['drawdown'] for r in rows),
        'positive_runs': sum(r['pnl'] > 0 for r in rows), 'worst_pnl': min(r['pnl'] for r in rows),
        'mean_volume': mean(r['volume'] for r in rows), 'mean_fees': mean(r['fees'] for r in rows),
        'quote_participation': mean(r['quote_steps']/r['steps'] for r in rows),
        'mean_markout': mean(r['markout'] for r in rows),
        'informed_volume_fraction': sum(r['informed_volume'] for r in rows)/max(1, sum(r['volume'] for r in rows)),
        'max_position': max(r['max_position'] for r in rows), 'halts': sum(r['halt'] is not None for r in rows)}
    for k, v in computed.items():
        require(close(v, summary[k]), f'summary mismatch: {k}')
    return computed


def group_check(rows, summaries, names, seeds, regimes, fee, steps=400):
    expected = {(n, s, r) for n in names for s in seeds for r in regimes}
    actual = [(r['strategy'], r['seed'], r['regime']) for r in rows]
    require(len(actual) == len(expected) and set(actual) == expected, 'incomplete or duplicate paired cases')
    require(all(r['steps'] == steps and r['maker_bps'] == fee for r in rows), 'inconsistent steps or fees')
    require(set(summaries) == set(names), 'unexpected strategy summaries')
    return {n: metric_check([r for r in rows if r['strategy'] == n], summaries[n]) for n in names}


def paired_check(rows, saved, baseline, candidate=CANDIDATE):
    matches = [p for p in saved if p['candidate'] == candidate and p['baseline'] == baseline]
    require(len(matches) == 1, 'missing/duplicate paired comparison')
    p = matches[0]
    fresh = paired_cluster_interval(rows, candidate, baseline)
    for k in ('pairs', 'seed_clusters', 'mean_paired_pnl_delta', 'wins', 'ties'):
        require(close(p[k], fresh[k]), 'paired comparison mismatch: '+k)
    require(len(p['bootstrap_95_interval']) == 2 and all(close(x,y) for x,y in zip(p['bootstrap_95_interval'], fresh['bootstrap_95_interval'])), 'paired interval mismatch')
    return fresh


def session_check(sessions, config):
    count = 0
    require(set(sessions) == set(REGIMES), 'missing regime')
    for group in sessions.values():
        require(set(group) == {'fixed','inventory','aegis_cost','selective_edge','online_adaptive'}, 'missing strategy')
        paths = set()
        for item in group.values():
            rows, s = item['records'], item['summary']
            require(len(rows) == config['steps'] and [r['step'] for r in rows] == list(range(config['steps'])), 'replay event mismatch')
            paths.add(tuple(r['price'] for r in rows))
            for key, value in {'pnl':rows[-1]['pnl'], 'fees':rows[-1]['fees'], 'volume':sum(r['volume'] for r in rows),
                               'drawdown':max(r['drawdown'] for r in rows), 'max_position':max(abs(r['position']) for r in rows),
                               'rejections':sum(r['rejected'] for r in rows)}.items():
                require(close(s[key], value), 'replay summary mismatch: '+key)
            require(s['max_position'] <= s['soft_limit'] <= s['position_limit'], 'replay inventory breach')
            count += 1
        require(len(paths)==1, 'strategies faced different reference paths')
    return count


def terminal_check(rows):
    require(bool(rows), 'no historical audit rows')
    keys=set()
    for r in rows:
        key=(r['symbol'],r['window'],r['strategy'])
        require(key not in keys, 'duplicate historical case'); keys.add(key)
        f,t=r['financial'],r['terminal']
        require(t['realized_gross_units']+t['open_gross_units']-t['fees_units']==f['pnl_units'], 'terminal PnL mismatch')
        require(t['fees_units']==f['fees_units'] and t['bought']+t['sold']==f['volume'] and t['bought']-t['sold']==f['final_position'], 'terminal fees/inventory mismatch')
        require(t['closed_pairs']==min(t['bought'],t['sold']) and min(t['bought'],t['sold'])>=0, 'paired-share mismatch')
        require(abs(f['final_position'])<=f['max_abs_position']<=10, 'historical position breach')
        for key,units in [('pnl_usd',f['pnl_units']),('gross_usd',f['pnl_units']+f['fees_units']),('fees_usd',f['fees_units']),('drawdown_usd',f['max_drawdown_units'])]:
            require(close(r[key],units/1_000_000), 'historical USD mismatch: '+key)
    return len(rows)


def load(root, name, evidence):
    if name not in evidence:
        return None
    raw=(root/'results'/(name+'.json')).read_bytes()
    require(hashlib.sha256(raw).hexdigest()==evidence[name]['sha256'], 'report changed during generation')
    return json.loads(raw)


def build_validation(root, payload):
    """Explicit engineering thresholds, not Yubi scoring or financial guarantees."""
    checks=[]; margins=[]; regimes=[]
    def add(group, name, state, observed, target, margin, source):
        checks.append(dict(group=group,name=name,status=state,observed=observed,target=target,margin=margin,source=source))
    def gate(group,name,ok,observed,target,margin,source):
        add(group,name,'PASS' if ok else 'FAIL',observed,target,margin,source)
    def attempt(name, fn):
        try:
            result=fn()
            if result is None:
                add('Evidence integrity',name,'NOT VERIFIED','Missing report','Required evidence available','—',name)
            else:
                add('Evidence integrity',name,'PASS','Reconciled','Saved rows agree with displayed totals','—',name)
            return result
        except (ValueError, KeyError, TypeError, ArithmeticError, AssertionError, OSError) as exc:
            add('Evidence integrity',name,'FAIL',str(exc),'Saved rows agree with displayed totals','—',name)
            return None
    try:
        n=session_check(payload['sessions'],payload['config'])
        gate('Engineering','Interactive replay consistency',True,f'{n} sessions','All summaries and common paths reconcile','0 mismatches','Fresh engine traces')
    except (ValueError,KeyError,TypeError,ArithmeticError) as exc:
        gate('Engineering','Interactive replay consistency',False,str(exc),'All summaries and common paths reconcile','Mismatch','Fresh engine traces')
    e=payload['evidence']
    def holdout():
        d=load(root,'holdout',e)
        if d is None:return None
        rows=d['primary_runs']; summary=group_check(rows,d['summary'],PRIMARY,HOLDOUT_SEEDS,REGIMES,0)
        pairs=paired_check(rows,d['paired_comparisons'],'inventory')
        stress=group_check([r for r in d['fee_stress_runs'] if r['maker_bps']==3],d['fee_stress_summary']['3'],PRIMARY,STRESS_SEEDS,('normal','toxic','mixed'),3)
        # Reconcile regime rows even though the displayed view previously showed only aggregate results.
        local_regimes=[]
        for regime in REGIMES:
            per=group_check([r for r in rows if r['regime']==regime],d['by_regime'][regime],PRIMARY,HOLDOUT_SEEDS,(regime,),0)
            c,b=per[CANDIDATE],per['inventory']
            local_regimes.append(dict(regime=regime,pnl=c['mean_pnl'],baseline=b['mean_pnl'],delta=c['mean_pnl']-b['mean_pnl'],positive=c['positive_runs'],runs=c['runs'],drawdown=c['mean_drawdown'],volume=c['mean_volume']))
        regimes.extend(local_regimes)
        return summary,pairs,stress
    h=attempt('holdout.json — primary, paired and 3 bps rows',holdout)
    def compare(title, summary, baseline, source):
        c,b=summary[CANDIDATE],summary[baseline]
        for name,a,old,unit,lower in [('Mean net PnL',c['mean_pnl'],b['mean_pnl'],'tick-lots',False),('Mean max drawdown',c['mean_drawdown'],b['mean_drawdown'],'tick-lots',True),('Profitable runs',100*c['positive_runs']/c['runs'],100*b['positive_runs']/b['runs'],'%',False),('Informed volume share',100*c['informed_volume_fraction'],100*b['informed_volume_fraction'],'%',True)]:
            delta=a-old
            improvement=(old-a if lower else a-old)/old*100 if old>0 and unit!='%' else None
            margins.append(dict(experiment=title,metric=name,baseline=baseline,candidate=a,comparator=old,delta=delta,unit=unit,relative_percent=improvement,source=source))
    if h:
        s,p,stress=h; c=s[CANDIDATE]; b=s['inventory']; rate=100*c['positive_runs']/c['runs']; dd=(1-c['mean_drawdown']/b['mean_drawdown'])*100 if b['mean_drawdown'] else 0
        compare('Primary holdout',s,'inventory','holdout.json'); compare('Primary holdout',s,'fixed','holdout.json')
        gate('Synthetic strategy','Mean net PnL',c['mean_pnl']>0,f"{c['mean_pnl']:,.2f} tick-lots",'> 0',f"{c['mean_pnl']:+,.2f}",'64 primary cases; zero maker bps')
        gate('Synthetic strategy','Profitable runs',rate>=80,f"{c['positive_runs']}/{c['runs']} ({rate:.1f}%)",'≥ 80% (project target)',f'{rate-80:+.1f} pp','holdout.json')
        gate('Synthetic strategy','Drawdown reduction vs inventory baseline',dd>=50,f'{dd:.1f}%','≥ 50% (project target)',f'{dd-50:+.1f} pp','holdout.json')
        low,high=p['bootstrap_95_interval']; gate('Synthetic strategy','Paired PnL advantage vs inventory',low>0,f'[{low:,.2f}, {high:,.2f}]','95% interval lower bound > 0',f'{low:+,.2f} tick-lots','8 seed clusters; descriptive bootstrap')
        gate('Synthetic strategy','Quote participation',c['quote_participation']>=.8 and c['mean_volume']>0,f"{100*c['quote_participation']:.1f}%; {c['mean_volume']:.1f} mean lots",'≥ 80% and nonzero mean volume (project target)',f"{100*c['quote_participation']-80:+.1f} pp",'holdout.json')
        v=stress[CANDIDATE]['mean_pnl']; gate('Synthetic strategy','3 bps original fee stress',v>0,f'{v:,.2f} tick-lots','> 0',f'{v:+,.2f}','12 cases; holdout.json')
    def confirmation():
        d=load(root,'performance',e)
        if d is None:return None
        names=('fixed','inventory','cost_fixed','cost_inventory',CANDIDATE)
        summary=group_check(d['confirmation_runs'],d['confirmation_summary'],names,CONFIRMATION_SEEDS,REGIMES,1)
        paired_check(d['confirmation_runs'],d['confirmation_paired'],'inventory')
        a,b=d['scale_cases']; require(a['steps']==400 and b['steps']==4000,'unexpected scale workloads')
        for v in (a,b):require(close(v['steps']/v['median_seconds'],v['steps_per_second']),'throughput mismatch')
        require(close(b['steps_per_second']/a['steps_per_second'],d['ratios']['throughput']),'scale ratio mismatch')
        return summary,d
    p=attempt('performance.json — confirmation and throughput',confirmation)
    if p:
        s,d=p; c=s[CANDIDATE]; compare('Post-selection confirmation',s,'inventory','performance.json')
        gate('Synthetic strategy','Confirmation mean net PnL',c['mean_pnl']>0,f"{c['mean_pnl']:,.2f} tick-lots",'> 0',f"{c['mean_pnl']:+,.2f}",'32 cases; 1 maker bps')
        gate('Risk','Confirmation inventory bound',c['max_position']<=50,f"{c['max_position']} lots",'≤ 50 lots',f"{50-c['max_position']} lots headroom",'performance.json')
        gate('Risk','Confirmation halts',c['halts']==0,str(c['halts']),'0 (project target)','0' if c['halts']==0 else f"{c['halts']} over target",'Halts are protective, not invariant failures')
        ratio=100*d['ratios']['throughput']; gate('Performance','10× throughput retention',ratio>=80,f'{ratio:.1f}%','≥ 80% (project target)',f'{ratio-80:+.1f} pp','Sequential simulation, not live capacity')
        latency=d['scale_cases'][1]['decision_latency']['p99_us']; gate('Performance','10× quote decision P99',latency<=100,f'{latency:.1f} µs','≤ 100 µs (project target)',f'{100-latency:.1f} µs headroom','Strategy only, excludes network/matching')
    def online():
        d=load(root,'online_evaluation',e)
        if d is None:return None
        groups=[]
        for fee in (1,3):
            rows=[r for r in d['synthetic'] if r['maker_bps']==fee]
            summary=group_check(rows,d['summary'][str(fee)],(CANDIDATE,'online_adaptive'),(14009,14011,14029,14033),REGIMES,fee)
            paired=paired_check(rows,[d['paired'][str(fee)]],CANDIDATE,'online_adaptive')
            groups.append((fee,summary,paired))
        return groups
    o=attempt('online_evaluation.json — paired synthetic rows',online)
    if o:
        for fee,summary,pair in o:
            a,b=summary['online_adaptive'],summary[CANDIDATE]
            delta=a['mean_pnl']-b['mean_pnl']; low,high=pair['bootstrap_95_interval']
            gate('Experimental strategy',f'Online Adaptive PnL advantage at {fee} bps',low>0,f'{delta:+,.2f} tick-lots; 95% [{low:,.2f}, {high:,.2f}]','Paired interval lower bound > 0',f'{low:+,.2f} tick-lots lower bound','4 seed clusters; descriptive, same generator')
    def hist():
        d=load(root,'historical_cost_aware',e)
        if d is None:return None
        require({x['symbol'] for x in d['datasets']}=={'AAPL','AMZN'},'unexpected instruments')
        rows=[]
        for ds in d['datasets']:
            hits=[r for r in ds['results'] if r['strategy']=='AEGIS-CostAware']; require(len(hits)==1,'missing/duplicate candidate')
            r=hits[0]; require(close(r['pnl_usd'],r['pnl_units']/1_000_000),'historical net mismatch'); rows.append(r)
        return rows
    historical=attempt('historical_cost_aware.json — candidate USD totals',hist)
    if historical:
        net=sum(r['pnl_usd'] for r in historical); gate('Historical strategy','Default strategy net PnL',net>0,f'${net:,.2f}','> $0',f'${net:+,.2f}','Two same-day development prefixes; hypothetical fills')
    def terminal():
        d=load(root,'historical_terminal_audit',e)
        if d is None:return None
        terminal_check(d['runs']); return d['runs']
    t=attempt('historical_terminal_audit.json — integer accounting',terminal)
    if t:
        er=[r for r in t if r['strategy']=='empirical_quote_value']
        if er:
            paired=sum(r['terminal']['closed_pairs'] for r in er); active=sum(r['terminal']['closed_pairs']>0 for r in er)
            gate('Historical strategy','Empirical candidate two-sided execution',active==len(er),f'{active}/{len(er)} windows; {paired} paired shares','≥ 1 paired share in every evaluated window',f'{len(er)-active} windows without a pair','Minimum diagnostic only; not proof of profitability')
    add('External validity','Independent trading-day historical evaluation','NOT VERIFIED','One date, two instruments','Unseen trading days and meaningful execution','—','LOBSTER samples')
    add('External validity','Live exchange / tournament execution','NOT VERIFIED','Offline only','Venue API, network and queue validation','—','No tournament specification or live venue connection')
    return dict(checks=checks,margins=margins,regimes=regimes,policy='Project-defined diagnostic thresholds, not an official Yubi score. PASS means the stated test passed, not trading success. Missing evidence is not a pass. Relative PnL uplift is omitted when baseline PnL is nonpositive; percentage-rate differences are percentage points. Saved report reconciliation is not a full independent rerun.')
