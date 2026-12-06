"""Extended paced synthetic mock validation; never a live trading certificate."""
import argparse
import json
from pathlib import Path
import sys
import tempfile
from time import perf_counter_ns, sleep
import tracemalloc

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from aegis_mm.domain import MarketSnapshot, OrderIntent, Side
from aegis_mm.ledger import MONEY_SCALE
from aegis_mm.live.journal import DurableOMS
from aegis_mm.live.mock import MockVenue, MockLink, MockSession, Outcome
from aegis_mm.live.monitor import inspect_session, LatencySamples
from aegis_mm.live.oms import Kind
from aegis_mm.live.recovery import recover_shutdown
from mock_endurance import setup, tick, require


def audit_fills(venue, initial_cash):
    """Independently sum authoritative synthetic executions, not OMS marks."""
    orders = {o.client_id: o for o in venue.orders}
    seen = set()
    cash, position, fees = initial_cash, 0, 0
    count = 0
    for _, report in venue.reports:
        if report.kind is not Kind.FILL:
            continue
        require(report.execution_id not in seen, 'duplicate execution in venue ledger')
        seen.add(report.execution_id)
        order = orders[report.client_id]
        require(report.venue_id == order.venue_id, 'venue identity mismatch')
        signed = report.quantity * order.intent.side.sign
        cash -= signed * report.price_ticks * MONEY_SCALE + report.fee_units
        position += signed
        fees += report.fee_units
        count += 1
        require(cash >= 0 and position >= 0, 'unfunded execution history')
    require((cash, position, fees) == (venue.cash_units, venue.position, venue.fees_units), 'independent ledger mismatch')
    return dict(cash=cash, position=position, fees=fees, fills=count)


def disposition(snap):
    if not snap['shutdown_clean'] or not snap['halt_reason']:
        return 'NO_GO_UNRESOLVED_ORDERS_OR_SESSION'
    if not snap['flat']:
        return 'NO_GO_RESIDUAL_INVENTORY'
    return 'MOCK_SHUTDOWN_VERIFIED'


def extended(folder, count, interval_ms):
    path, oms, s, r = setup(folder, 'extended', count*100+101, count*2+2)
    initial_cash = oms.cash_units
    latency = LatencySamples(count)
    lateness = LatencySamples(count)
    interval_ns = interval_ms * 1_000_000
    peak_position = 0
    tracemalloc.start()
    start = perf_counter_ns()
    try:
        with oms:
            for i in range(count):
                scheduled = start+i*interval_ns
                delay = scheduled-perf_counter_ns()
                if delay>0: sleep(delay/1e9)
                began = perf_counter_ns()
                lateness.add(max(0,began-scheduled) if interval_ns else 0)
                t=i*100+1
                ids=tick(r,i+1,t)
                s.advance(t+20)
                side=Side.SELL if oms.position else Side.BUY
                candidates=[o for o in s.link.venue.orders if o.client_id in ids and o.intent.side is side and o.remaining]
                if candidates:
                    o=candidates[0]
                    s.fill(o.client_id,o.remaining,t+21)
                s.advance(t+32)
                for o in oms.orders:
                    if o.remaining: s.cancel(o.client_id,t+33)
                s.advance(t+54)
                snap=inspect_session(s)
                require(snap['shutdown_clean'] and not oms.halt_reason,'extended workload state failure')
                peak_position=max(peak_position,oms.position)
                latency.add(perf_counter_ns()-began)
            r.heartbeat(count*100+101); r.heartbeat(count*100+121)
            snap=inspect_session(s)
            require(disposition(snap)=='MOCK_SHUTDOWN_VERIFIED','normal workload shutdown failed')
            audit=audit_fills(s.link.venue,initial_cash)
            require(audit['fills']>0 and audit['fees']>0,'no trading activity')
            saved=(oms.orders,oms.cash_units,oms.position,oms.fees_units,oms.reservations())
            events, head=oms.journal_head
        elapsed=perf_counter_ns()-start
        _,peak=tracemalloc.get_traced_memory()
    finally:
        tracemalloc.stop(); oms.close()
    begin=perf_counter_ns()
    with DurableOMS.recover(path) as recovered:
        require(saved==(recovered.orders,recovered.cash_units,recovered.position,recovered.fees_units,recovered.reservations()),'extended replay mismatch')
        require(recovered.halt_reason is not None,'restart reopened')
        s.link.cursor=0
        restarted=MockSession(recovered,s.link,50)
        restarted.advance(s.link.now+1)
        require(disposition(inspect_session(restarted))=='MOCK_SHUTDOWN_VERIFIED','restart not reconciled')
    replay=perf_counter_ns()-begin
    return dict(observations=count,target_interval_ms=interval_ms,elapsed_ns=elapsed,
                observations_per_second=count*1e9/elapsed,latency=latency.summary(),
                scheduling_lateness=lateness.summary() if interval_ns else None,
                iterations_over_target=sum(v>interval_ns for v in latency.values) if interval_ns else None,
                accepted_orders=r.accepted,peak_position=peak_position,peak_python_traced_bytes=peak,
                journal_events=events,journal_head_sha256=head,journal_db_bytes=path.stat().st_size,
                replay_and_reconcile_ns=replay,independent_fill_count=audit['fills'],shutdown=disposition(snap))


MODES=('lost_before','lost_after','lost_cancel','lost_retry','partial_race','full_race','cancel_lost_after','disconnected')
DELAYS=((2,3),(10,10),(25,35))


def fault_trial(folder, mode, command, report):
    require(mode in MODES and command>=2 and report>=1,'invalid trial')
    initial=1000*MONEY_SCALE
    name=f'{mode}-{command}-{report}'
    path=Path(folder)/(name+'.db')
    venue=MockVenue(initial); link=MockLink(venue,command,report)
    drain=command+report+1
    timeout=drain+5
    with DurableOMS.create(path,name,initial) as oms:
        s=MockSession(oms,link,timeout)
        s.market(MarketSnapshot(1,99,101,10,10),1)
        outcome={'lost_before':Outcome.LOST_BEFORE,'lost_after':Outcome.LOST_AFTER}.get(mode,Outcome.NORMAL)
        cid=s.submit(OrderIntent(Side.BUY,99,2),2,outcome)
        t=2+drain
        if mode=='lost_after':
            require(not recover_shutdown(s,3)['accepted'],'pending command fence bypass')
        s.advance(t)
        if mode not in ('lost_before','lost_after'):
            if mode=='disconnected':
                s.disconnect(t+1); t+=1
            else:
                s.cancel(cid,t+1,Outcome.LOST_AFTER if mode=='cancel_lost_after' else Outcome.LOST_BEFORE)
                t+=1
        if mode=='disconnected':
            require(not recover_shutdown(s,t+1)['accepted'],'disconnected fence bypass')
            t+=1
        else:
            if mode=='cancel_lost_after':
                require(not recover_shutdown(s,t+1)['accepted'],'pending cancel fence bypass')
                t+=drain
            if mode=='lost_retry':
                require(recover_shutdown(s,t+1,outcome=Outcome.LOST_BEFORE)['accepted'],'retry not attempted')
                require(not inspect_session(s)['shutdown_clean'],'lost retry marked clean')
                require(oms.reservations()[0]>0,'lost retry released funding')
                t+=1
            t+=1
            recovery=recover_shutdown(s,t)
            require(recovery['accepted'],'valid fence refused')
            if mode in ('partial_race','full_race'):
                s.fill(cid,1 if mode=='partial_race' else 2,t+1)
            t+=drain
            s.advance(t)
        snap=inspect_session(s)
        expected=('NO_GO_UNRESOLVED_ORDERS_OR_SESSION' if mode=='disconnected' else
                  'NO_GO_RESIDUAL_INVENTORY' if mode in ('partial_race','full_race') else 'MOCK_SHUTDOWN_VERIFIED')
        require(disposition(snap)==expected,'wrong fault disposition')
        require(snap['funding_ok'] and oms.halt_reason,'fault failed closed')
        require(len(venue.orders)==int(mode!='lost_before'),'unexpected resubmission')
        audit_fills(venue,initial)
        saved=(oms.orders,oms.cash_units,oms.position,oms.fees_units,oms.reservations())
    with DurableOMS.recover(path) as recovered:
        link.cursor=0; s=MockSession(recovered,link,timeout)
        s.advance(t+1)
        require(saved==(recovered.orders,recovered.cash_units,recovered.position,recovered.fees_units,recovered.reservations()),'fault restart mismatch')
        require(disposition(inspect_session(s))==expected,'fault restart changed disposition')
        try: s.submit(OrderIntent(Side.BUY,99,1),link.now)
        except ValueError: pass
        else: raise RuntimeError('new trading after restart')
        require(len(venue.orders)==int(mode!='lost_before'),'duplicate submission after restart')
    return dict(scenario=mode,command_ns=command,report_ns=report,disposition=expected,
                clean_orders=snap['shutdown_clean'],flat=snap['flat'],position=snap['position'],restart_preserved=True)


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--observations',type=int,default=600)
    parser.add_argument('--interval-ms',type=int,default=50,help='wall-clock pacing only, 0 for unpaced')
    args=parser.parse_args()
    if not 2<=args.observations<=1000 or args.observations%2 or not 0<=args.interval_ms<=1000:
        parser.error('observations must be even, 2–1000; interval 0–1000 ms')
    with tempfile.TemporaryDirectory() as folder:
        extended_result=extended(folder,args.observations,args.interval_ms)
        print('PASS: extended workload and restart',flush=True)
        trials=[]
        for command,report in DELAYS:
            trials.extend(fault_trial(folder,m,command,report) for m in MODES)
            print(f'PASS: {len(trials)}/24 fault trials',flush=True)
    counts={v:sum(t['disposition']==v for t in trials) for v in sorted({t['disposition'] for t in trials})}
    print(json.dumps(dict(scope='wall-clock paced or unpaced local virtual-clock supplied-fill mock; no live venue or profitability evidence',
                          extended=extended_result,fault_dispositions=counts,trials=trials,actual_live_ready=False),indent=2))
    print('PASS: expected mock dispositions verified; unresolved session and residual inventory remain NO-GO')

if __name__=='__main__': main()
