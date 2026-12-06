"""Bounded cancellation-only recovery demonstration, local mock only."""
import json
from pathlib import Path
import sys
import tempfile
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'src'))
from aegis_mm.domain import MarketSnapshot, OrderIntent, Side
from aegis_mm.ledger import MONEY_SCALE
from aegis_mm.live.journal import DurableOMS
from aegis_mm.live.mock import MockVenue, MockLink, MockSession, Outcome
from aegis_mm.live.monitor import inspect_session
from aegis_mm.live.recovery import recover_shutdown


def check(ok, message):
    if not ok: raise RuntimeError(message)


def exercise(folder, scenario):
    cash=1000*MONEY_SCALE
    path=Path(folder)/(scenario+'.db')
    venue=MockVenue(cash); link=MockLink(venue)
    with DurableOMS.create(path,scenario,cash) as oms:
        s=MockSession(oms,link,50)
        s.market(MarketSnapshot(1,99,101,10,10),1)
        cid=s.submit(OrderIntent(Side.BUY,99,2),2,
                     Outcome.LOST_BEFORE if scenario=='lost_before' else Outcome.NORMAL)
        if scenario!='lost_before':
            s.advance(22); s.disconnect(23); s.cancel(cid,24); s.reconnect(25)
        before=inspect_session(s)
        check(not before['shutdown_clean'],'expected unresolved original fault')
        now=link.now+1
        result=recover_shutdown(s,now)
        check(result['accepted'],'recovery not accepted')
        if scenario=='partial_fill_race': s.fill(cid,1,now+1)
        s.advance(now+20)
        after=inspect_session(s)
        check(after['shutdown_clean'] and after['halt_reason'],'unclean recovery')
        check(after['flat']==(scenario!='partial_fill_race'),'wrong position status')
        check(len(venue.orders)==int(scenario!='lost_before'),'unexpected extra order')
        check(all(s.compare().values()),'account mismatch')
        saved=(oms.orders,oms.cash_units,oms.position,oms.fees_units,oms.reservations())
    with DurableOMS.recover(path) as oms:
        link.cursor=0; s=MockSession(oms,link,50); s.advance(link.now+1)
        check(saved==(oms.orders,oms.cash_units,oms.position,oms.fees_units,oms.reservations()),'restart mismatch')
        check(inspect_session(s)['shutdown_clean'],'recovered journal not clean')
        try: s.submit(OrderIntent(Side.BUY,99,1),link.now)
        except ValueError: blocked=True
        else: blocked=False
        check(blocked,'new risk allowed')
    return dict(scenario=scenario,before_clean=before['shutdown_clean'],before_unknown=before['unknown'],
                before_venue_open=before['venue_open'],recovery=result,after_clean=after['shutdown_clean'],
                after_venue_open=after['venue_open'],after_unknown=after['unknown'],after_flat=after['flat'],
                restart_reconciled=True,new_risk_blocked=blocked)


def main():
    with tempfile.TemporaryDirectory() as folder:
        results=[exercise(folder,name) for name in ('lost_before','disconnect_cancel','partial_fill_race')]
    print(json.dumps(dict(scope='local mock only; full command/report fence; no actual venue authority',
                          scenarios=results,actual_live_ready=False),indent=2))
    print('PASS: three bounded shutdown recovery scenarios; no automatic resubmission or reopening')

if __name__=='__main__': main()
