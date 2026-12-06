"""Synthetic restart reconciliation demo; no network or persistent venue."""
import json
from pathlib import Path
import sys
import tempfile
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'src'))
from aegis_mm.domain import MarketSnapshot, OrderIntent, Side
from aegis_mm.ledger import MONEY_SCALE
from aegis_mm.live.journal import DurableOMS
from aegis_mm.live.mock import MockVenue, MockLink, MockSession


def main():
    with tempfile.TemporaryDirectory() as folder:
        path=Path(folder)/'session.sqlite'
        venue=MockVenue(1000*MONEY_SCALE)
        link=MockLink(venue,10,10)
        with DurableOMS.create(path,'restart-demo',1000*MONEY_SCALE) as oms:
            session=MockSession(oms,link,50)
            session.market(MarketSnapshot(1,99,101,10,10),1)
            cid=session.submit(OrderIntent(Side.BUY,99,3),2)
            session.advance(22)
            session.cancel(cid,23)
        # The mock venue survives client restart and receives an execution.
        link.advance(30)
        venue.fill(30,cid,1)
        link.advance(43)
        with DurableOMS.recover(path) as oms:
            link.cursor=0
            session=MockSession(oms,link,50)
            session.advance(43)
            checks=session.compare()
            if not all(checks.values()) or oms.position!=1 or oms.cash_units!=901*MONEY_SCALE-99 or oms.reservations()!=(0,0,0):
                raise RuntimeError('restart reconciliation failed')
            try:
                session.submit(OrderIntent(Side.BUY,99,1),44)
            except ValueError as e:
                if 'halted' not in str(e): raise
            else:
                raise RuntimeError('unexpected automatic reopen')
            n,h=oms.journal_head
            print(json.dumps({'scope':'synthetic client restart; venue simulated in memory',
                              'reconciliation':checks,'position':oms.position,'cash_units':oms.cash_units,
                              'fees_units':oms.fees_units,'reservations':oms.reservations(),
                              'journal_events':n,'journal_head_sha256':h,'new_risk_blocked':True,
                              'halt_reason':oms.halt_reason},indent=2))
    print('PASS: journal recovery and mock reconciliation')

if __name__=='__main__': main()
