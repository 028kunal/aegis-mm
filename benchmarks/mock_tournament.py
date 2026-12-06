"""Automatic quote generation through the durable mock path, no real market."""
import json
from pathlib import Path
import sys
import tempfile
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'src'))
from aegis_mm.domain import MarketSnapshot,Side
from aegis_mm.ledger import MONEY_SCALE
from aegis_mm.cost_aware import AegisCostAware,CostPolicy
from aegis_mm.strategy import StrategyConfig
from aegis_mm.live.journal import DurableOMS
from aegis_mm.live.mock import MockVenue,MockLink,MockSession
from aegis_mm.live.tournament import TournamentRunner,TournamentPolicy


def main():
    cash=10000*MONEY_SCALE
    with tempfile.TemporaryDirectory() as folder:
        venue=MockVenue(cash)
        link=MockLink(venue,10,10)
        with DurableOMS.create(Path(folder)/'tournament.sqlite','mock-tournament',cash) as oms:
            session=MockSession(oms,link,50)
            strategy=AegisCostAware(CostPolicy(maker_bps=1),StrategyConfig(size=2))
            runner=TournamentRunner(session,strategy,TournamentPolicy(end_ns=100,max_new_per_window=4,max_new_orders=4))
            def tick(seq,t):
                return runner.on_market('MOCK',MarketSnapshot(seq,99,101,20,20),t)
            buy,=tick(1,1)
            # Explicit synthetic fills test protocol and account handling only.
            entry=next(o for o in oms.orders if o.client_id==buy)
            session.fill(buy,entry.intent.quantity,22)
            ids=tick(2,32)
            sell=next(o for o in oms.orders if o.client_id in ids and o.intent.side is Side.SELL)
            session.fill(sell.client_id,sell.intent.quantity,53)
            runner.heartbeat(100)
            runner.heartbeat(120)
            checks=session.compare()
            if not all(checks.values()) or oms.reservations()!=(0,0,0) or oms.position!=0 or oms.halt_reason!='tournament_end':
                raise RuntimeError('mock tournament reconciliation or shutdown failed')
            if tick(3,121):
                raise RuntimeError('unexpected post-session submissions')
            print(json.dumps({'scope':'synthetic virtual-clock mock; supplied fills; illustrative rules; no network or profitability evidence',
                              'strategy':'AegisCostAware','quote_decisions':runner.decisions,'submission_attempts':runner.attempts,
                              'local_acceptances':runner.accepted,'local_rejections':runner.rejected,'position':oms.position,
                              'reconciliation':checks,'journal_events':oms.journal_head[0],
                              'new_risk_blocked':True,'halt_reason':oms.halt_reason},indent=2))
    print('PASS: automatic strategy-driven mock tournament')

if __name__=='__main__': main()
