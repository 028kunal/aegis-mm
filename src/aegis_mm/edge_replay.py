"""Time-based passive replay sensitivity model; original historical replay unchanged."""
from dataclasses import dataclass, replace
from .domain import MarketSnapshot, OrderIntent, Side, require_int
from .historical import Event, ReplayConfig, ReplayResult, RAW_PER_TICK
from .ledger import ExecutionLedger, DrawdownTracker, MONEY_SCALE, Account
from .order_book import Fill, RestingOrder
from .risk import RiskGate
from .simulator import Observation, Strategy

@dataclass(frozen=True, slots=True)
class TerminalAudit:
    realized_gross_units: int
    open_gross_units: int
    fees_units: int
    bought: int
    sold: int
    closed_pairs: int
    flat_pnl_estimate_units: int | None
    flat_estimate_status: str


def audit_terminal(account: Account, market: MarketSnapshot, mark2: int, trading: bool, taker_bps: int) -> TerminalAudit:
    """Decompose marked PnL; estimate a hypothetical immediate BBO close only if depth suffices."""
    require_int('taker_bps', taker_bps)
    if taker_bps > MONEY_SCALE: raise ValueError('invalid fee')
    q=account.position; v=account.volume
    if abs(q)>v or (v+q)%2: raise ValueError('invalid inventory/volume reconciliation')
    bought=(v+q)//2; sold=(v-q)//2
    realized=account.realized_gross_units; opened=account.unrealized_units(mark2)
    pnl=account.pnl_units(mark2)
    if realized+opened-account.fees_units!=pnl: raise AssertionError('PnL reconciliation')
    flat=None; status='unavailable'
    if not q:
        flat=pnl; status='already_flat'
    elif trading and market.best_bid is not None and market.best_ask is not None:
        price=market.best_bid if q>0 else market.best_ask
        depth=market.bid_size if q>0 else market.ask_size
        if depth>=abs(q):
            flat=pnl+q*(2*price-mark2)*(MONEY_SCALE//2)-abs(q)*price*taker_bps
            status='displayed_bbo_estimate'
        else: status='insufficient_displayed_depth'
    else: status='halt_or_missing_book'
    return TerminalAudit(realized,opened,account.fees_units,bought,sold,min(bought,sold),flat,status)


@dataclass(frozen=True, slots=True)
class TimedResult:
    financial: ReplayResult
    eligible_events: int
    active_quote_events: int
    decision_events: int
    refreshes: int
    accepted_orders: int
    expired_or_cancelled: int
    visible_volume: int
    terminal: TerminalAudit


def effective_book(m, orders):
    bid, ask, bq, aq = m.best_bid, m.best_ask, m.bid_size, m.ask_size
    for o in orders:
        if o.side is Side.BUY and o.price_ticks >= bid:
            bq = o.remaining if o.price_ticks > bid else bq + o.remaining
            bid = o.price_ticks
        elif o.side is Side.SELL and o.price_ticks <= ask:
            aq = o.remaining if o.price_ticks < ask else aq + o.remaining
            ask = o.price_ticks
    return MarketSnapshot(m.sequence,bid,ask,bq,aq)


def replay_timed(events, strategy: Strategy, config=ReplayConfig(), *, refresh_ns=100_000_000):
    """All strategies see identical tape; refresh on first event at/after deadline.
    New orders activate after latency, cancellations synchronous. No queue claim.
    Crossed pending/resting orders are cancelled, never converted to taker fills.
    """
    require_int('refresh_ns',refresh_ns,1)
    if refresh_ns <= config.latency_ns: raise ValueError('refresh must exceed activation latency')
    c=config; ledger=ExecutionLedger({'candidate':c.initial_cash_units,'historical_counterparty':c.initial_cash_units},c.fees)
    gate=RiskGate(c.risk,c.position_limit,c.max_order_size,c.initial_cash_units)
    dd=DrawdownTracker(c.initial_cash_units)
    live=[]; prev=None; issued=None; next_id=1; mark2=2; ref=1; trading=True
    rows=visible=volume=rejected=maxpos=start=0
    eligible=active=decisions=refreshes=accepted=cancelled=visible_volume=0
    for e in events:
        if e.market.sequence != rows or (prev is not None and e.timestamp_ns < prev.timestamp_ns):
            raise ValueError('non-contiguous or unordered replay')
        if prev is None: start=e.timestamp_ns
        if e.kind == 7:
            trading=e.price_raw==1; cancelled+=len(live); live=[]; issued=None
        # Hard expiry at deadline, even if no events occurred in between.
        if issued is not None and e.timestamp_ns >= issued+refresh_ns:
            cancelled+=len(live); live=[]; issued=None
        is_active=(trading and issued is not None and e.timestamp_ns>issued and e.timestamp_ns-issued>=c.latency_ns)
        if is_active and live: active+=1
        trades=[]; signed=total=agent_signed=0
        if e.kind==4:
            visible+=1; visible_volume+=e.size; signed=-e.direction*e.size; total=e.size
            if is_active:
                side=Side.BUY if e.direction==1 else Side.SELL; left=e.size
                for o in sorted(live,key=lambda x:(-x.side.sign*x.price_ticks,x.order_id)):
                    if not left: break
                    if o.side is not side or side.sign*(o.price_ticks*RAW_PER_TICK-e.price_raw)<=0: continue
                    qty=min(left,o.remaining)
                    ledger.record(Fill(ledger.fill_count+1,o.order_id,next_id,'candidate','historical_counterparty',Side.SELL if side is Side.BUY else Side.BUY,o.price_ticks,qty))
                    next_id+=1; left-=qty; volume+=qty; agent_signed+=side.sign*qty; trades.append((side.sign*qty,o.price_ticks))
                    live.remove(o)
                    if qty<o.remaining: live.append(replace(o,remaining=o.remaining-qty))
                    a=ledger.account('candidate'); gate.mark(a.position,ref,a.equity_units(mark2))
                    if gate.halt_reason: cancelled+=len(live); live=[]; break
        m=e.market
        if m.best_bid is not None and m.best_ask is not None:
            mark2=m.best_bid+m.best_ask; ref=max(1,mark2//2)
        a=ledger.account('candidate'); eq=a.equity_units(mark2); dd.update(eq); maxpos=max(maxpos,abs(a.position))
        ready=gate.begin(rows,m,ref,a.position,eq)
        if not ready or not trading:
            cancelled+=len(live); live=[]; issued=None
        else:
            eligible+=1
            # Recheck every outstanding reservation against the observed book;
            # remove stale/crossed/notional-unsafe orders before the next event.
            keep=[]
            for o in live:
                reason=gate.reject_reason(rows,OrderIntent(o.side,o.price_ticks,o.remaining),effective_book(m,keep),a.position,tuple(keep))
                if reason: cancelled+=1
                else: keep.append(o)
            live=keep
            if gate.halt_reason: cancelled+=len(live); live=[]
            else:
                markout=sum(s*(mark2-2*p)*(MONEY_SCALE//2) for s,p in trades)
                obs=Observation(rows,m,ref,a.position,a.cash_units,eq,signed,total,agent_signed,markout)
                proposals=strategy.quote(obs); decisions+=1
                if not isinstance(proposals,tuple) or any(not isinstance(o,OrderIntent) for o in proposals): raise ValueError('invalid proposals')
                if issued is None:
                    issued=e.timestamp_ns; refreshes+=1
                    for i,o in enumerate(proposals):
                        if i>=c.risk.max_proposals: rejected+=len(proposals)-i; break
                        reason=gate.reject_reason(rows,o,effective_book(m,live),a.position,tuple(live))
                        if reason: rejected+=1; continue
                        live.append(RestingOrder(next_id,'candidate',o.side,o.price_ticks,o.quantity)); next_id+=1; accepted+=1
                    if gate.halt_reason: cancelled+=len(live); live=[]
        gate.verify_exposure(a.position,tuple(live))
        if rows%1000==0: ledger.verify_invariants(mark2)
        prev=e; rows+=1
    if rows<2: raise ValueError('at least two events required')
    ledger.verify_invariants(mark2); a=ledger.account('candidate')
    return TimedResult(ReplayResult(rows,visible,ledger.fill_count,volume,a.pnl_units(mark2),dd.max_drawdown_units,a.position,maxpos,a.fees_units,rejected,gate.halt_reason,start,prev.timestamp_ns),eligible,active,decisions,refreshes,accepted,cancelled,visible_volume,audit_terminal(a,prev.market,mark2,trading,c.fees.taker_bps))
