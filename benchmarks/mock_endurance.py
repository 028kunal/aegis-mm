"""Finite deterministic synthetic workload, not live or historical evidence."""
import argparse
import json
from pathlib import Path
import sys
import tempfile
from time import perf_counter_ns
import tracemalloc
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'src'))
from aegis_mm.domain import MarketSnapshot, Side
from aegis_mm.ledger import MONEY_SCALE
from aegis_mm.cost_aware import AegisCostAware, CostPolicy
from aegis_mm.strategy import StrategyConfig
from aegis_mm.live.journal import DurableOMS
from aegis_mm.live.mock import MockVenue, MockLink, MockSession, Outcome
from aegis_mm.live.tournament import TournamentPolicy, TournamentRunner
from aegis_mm.live.oms import Limits, State
from aegis_mm.live.monitor import inspect_session, LatencySamples


def require(ok, message):
    if not ok: raise RuntimeError(message)


def setup(folder, name, end, cap):
    cash=10000*MONEY_SCALE
    path=Path(folder)/(name+'.sqlite')
    oms=DurableOMS.create(path,name,cash,Limits(market_age_ns=1000))
    venue=MockVenue(cash)
    session=MockSession(oms,MockLink(venue,10,10),50)
    strategy=AegisCostAware(CostPolicy(maker_bps=1),StrategyConfig(size=2))
    runner=TournamentRunner(session,strategy,TournamentPolicy(end_ns=end,max_new_orders=cap,max_new_per_window=cap))
    return path, oms, session, runner


def tick(runner,seq,now):
    return runner.on_market('MOCK',MarketSnapshot(seq,99,101,20,20),now)


def workload(folder, count):
    path, oms, s, r=setup(folder,f'load-{count}',count*100+101,count*2+2)
    latency=LatencySamples(count)
    peak_position=0
    tracemalloc.start()
    start=perf_counter_ns()
    try:
        with oms:
            for i in range(count):
                t=i*100+1
                began=perf_counter_ns()
                ids=tick(r,i+1,t)
                # Only supplied fills; alternate inventory acquisition and disposal.
                s.advance(t+20)
                side=Side.SELL if oms.position else Side.BUY
                candidates=[o for o in s.link.venue.orders if o.client_id in ids and o.intent.side is side and o.remaining]
                if candidates:
                    o=candidates[0]
                    s.fill(o.client_id,o.remaining,t+21)
                s.advance(t+32)
                # Cancel all remaining quotes without latching normal session stop.
                for o in oms.orders:
                    if o.remaining: s.cancel(o.client_id,t+33)
                s.advance(t+54)
                latency.add(perf_counter_ns()-began)
                snap=inspect_session(s)
                require(snap['shutdown_clean'] and not oms.halt_reason,'workload reconciliation/funding failure')
                peak_position=max(peak_position,oms.position)
            r.heartbeat(count*100+101)
            r.heartbeat(count*100+121)
            snap=inspect_session(s)
            require(snap['shutdown_clean'] and oms.halt_reason=='tournament_end','unclean normal shutdown')
            require(r.attempts>0 and s.link.venue.fees_units>0,'no execution activity')
            saved=(oms.cash_units,oms.position,oms.fees_units,oms.orders)
            journal_events=oms.journal_head[0]
        elapsed=perf_counter_ns()-start
        _, peak=tracemalloc.get_traced_memory()
    finally:
        tracemalloc.stop()
        oms.close()
    before=perf_counter_ns()
    with DurableOMS.recover(path) as recovered:
        require(saved==(recovered.cash_units,recovered.position,recovered.fees_units,recovered.orders),'restart mismatch')
        require(recovered.halt_reason is not None,'restart not halted')
    replay_ns=perf_counter_ns()-before
    return dict(observations=count,attempts=r.attempts,accepted=r.accepted,peak_position=peak_position,
                elapsed_ns=elapsed,observations_per_second=count*1e9/elapsed,
                iteration_latency=latency.summary(),peak_python_traced_bytes=peak,
                journal_events=journal_events,journal_db_bytes=path.stat().st_size,
                replay_ns=replay_ns,shutdown=snap)


def fault(folder, name):
    _, oms,s,r=setup(folder,name,10000,20)
    with oms:
        if name=='lost_before':
            from aegis_mm.domain import OrderIntent
            s.market(MarketSnapshot(1,99,101,20,20),1)
            s.submit(OrderIntent(Side.BUY,98,1),2,Outcome.LOST_BEFORE)
            s.advance(100)
        else:
            cid,=tick(r,1,1)
            s.advance(21)
            if name=='stale':
                # Trigger stale-feed protection before the scheduled session end.
                r.heartbeat(1100); r.heartbeat(1120)
            elif name=='sequence_gap':
                try: tick(r,3,22)
                except ValueError: pass
                else: raise RuntimeError('gap accepted')
                r.heartbeat(42)
            elif name=='disconnect_cancel':
                s.disconnect(22)
                r.heartbeat(23)  # cancel attempt lost while disconnected
                s.reconnect(24); r.heartbeat(50)
            else: raise ValueError('unknown fault')
        snap=inspect_session(s)
        expected={'stale':'stale_market','sequence_gap':'market_sequence_gap_or_reversal',
                  'lost_before':'ambiguous_order_outcome','disconnect_cancel':'transport_disconnected'}
        require(snap['funding_ok'] and oms.halt_reason==expected[name],'fault failed closed')
        from aegis_mm.domain import OrderIntent
        try: s.submit(OrderIntent(Side.BUY,98,1),s.link.now)
        except ValueError: blocked=True
        else: blocked=False
        require(blocked,'new risk allowed after fault')
        if name in ('lost_before','disconnect_cancel'):
            require(not snap['shutdown_clean'] and snap['unknown']>0,'ambiguous order incorrectly resolved')
        else:
            require(snap['shutdown_clean'],'unexpected unresolved order')
        return dict(scenario=name,new_risk_blocked=blocked,**snap)


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--base',type=int,default=20,help='observations at 1x; 5x and 10x follow (2–100)')
    args=parser.parse_args()
    if not 2<=args.base<=100: parser.error('--base must be 2–100')
    with tempfile.TemporaryDirectory() as folder:
        loads=[]
        for factor in (1,5,10):
            loads.append(workload(folder,args.base*factor))
            print(f'[{factor}x] synthetic workload and restart PASS',flush=True)
        faults=[fault(folder,name) for name in ('stale','sequence_gap','lost_before','disconnect_cancel')]
    print(json.dumps(dict(scope='local virtual-clock supplied-fill mock; finite workload, not real-time endurance or profitability',
                          loads=loads,faults=faults,actual_live_ready=False),indent=2))
    print('PASS: finite mock workloads and fail-closed fault checks; unresolved cancellations remain NO-GO')

if __name__=='__main__': main()
