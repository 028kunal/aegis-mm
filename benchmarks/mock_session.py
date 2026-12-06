"""Local deterministic execution demonstration (no network)."""
import json
from pathlib import Path
import sys
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'src'))
from aegis_mm.domain import MarketSnapshot, OrderIntent, Side
from aegis_mm.ledger import MONEY_SCALE
from aegis_mm.live.oms import OMS
from aegis_mm.live.mock import MockVenue, MockLink, MockSession


def main():
    venue=MockVenue(1000*MONEY_SCALE)
    oms=OMS('demo',1000*MONEY_SCALE)
    session=MockSession(oms,MockLink(venue,10,10),50)
    session.market(MarketSnapshot(1,99,101,10,10),1)
    order=session.submit(OrderIntent(Side.BUY,99,3),2)
    session.advance(22)
    session.cancel(order,23)
    session.fill(order,1,30)
    session.advance(43)
    first=session.compare()
    if not all(first.values()) or oms.reservations()!=(0,0,0) or oms.position!=1:
        raise RuntimeError('cancel race reconciliation failed')
    sell=session.submit(OrderIntent(Side.SELL,101,1),44)
    session.advance(64)
    session.disconnect(65)
    session.fill(sell,1,66)
    session.reconnect(76)
    second=session.compare()
    if not all(second.values()) or oms.position!=0 or oms.cash_units!=1002*MONEY_SCALE-200:
        raise RuntimeError('disconnect recovery reconciliation failed')
    try:
        session.submit(OrderIntent(Side.BUY,99,1),77)
    except ValueError:
        blocked=True
    else:
        raise RuntimeError('latched risk gate reopened')
    print(json.dumps({'scope':'local synthetic mock, no network or profitability evidence',
                      'cancel_race_reconciled':all(first.values()),
                      'disconnect_replay_reconciled':all(second.values()),
                      'cash_units':oms.cash_units,'position':oms.position,'fees_units':oms.fees_units,
                      'halt_reason':oms.halt_reason,'new_risk_blocked':blocked},indent=2))
    print('PASS: deterministic mock session')

if __name__=='__main__':
    main()
