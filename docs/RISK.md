# Independent risk policy

The simulator owns a new `RiskGate` per session. A strategy only proposes immutable
`OrderIntent` values; it never receives the book, ledger or gate. The single writer
checks every proposed order against the actual current book and candidate account.
The matching engine independently enforces post-only execution and self-trade prevention.

## Admission invariants

For position q, absolute position limit L, remaining own buy lots B and sell lots S:

- q + B <= L, and -q + S <= L. Opposite-side orders are never netted.
- For a new order, include its full quantity in the corresponding reservation.
- Projected position notional at the current reference is capped independently of
  lot limits. Resting quote notional per side is the sum of price x remaining lots.
- Each order must be within the configured quantity and reference-price collar,
  strictly passive against the current opposite best quote, and inside the per-step
  proposal budget. Missing one-sided liquidity temporarily suspends quoting.
- All risk thresholds, cash, prices and quantities are exact integers. Monetary
  units use the ledger's scale (10,000 units = one tick-lot).

The default policy allows at most 50 position lots and 10 lots per order (simulation
configuration); 32 proposals/step, a 100-tick price collar, 1,000,000 tick-lots of
marked position notional, 1,000,000 tick-lots of resting notional per side, and
20,000 tick-lots of loss or drawdown (risk configuration). These are illustrative
simulation limits, not exchange rules or a real brokerage margin model. All three
strategies use the identical gate in the comparison. Negative cash is permitted
under the synthetic margin model; notional limits are not a collateral guarantee.

## Circuit breaker and observable results

The gate checks sequence continuity at the start of a frame, rejects stale admission
state, checks equity and position at the start of the frame, after each incoming
IOC order has finished matching, and after the next reference mark. Thresholds
are inclusive for loss and drawdown, exclusive for notional/position breaches.
The first halt reason is latched. Candidate orders are canceled synchronously;
no later quotes or candidate fills are permitted. Risk rejections are counted by
reason and each result records the halt step and reason. The gate's peak includes
intra-step checks; the existing reported drawdown uses end-of-step marks only.
A malformed strategy output aborts the simulation rather than being executed.

This is not a stop-loss guarantee: prices can gap, one incoming IOC can generate
multiple fills before a risk check, and the candidate may retain an open position
that continues gaining or losing value after a halt. No fictitious mid-price
liquidation is assumed. Position notional may rise above its admission limit when
prices move; this triggers a halt, not a claim of an invariant on exogenous prices.
Sequence checks are simulation freshness checks, not wall-clock network timeouts.
The strategy is trusted Python code, not a security sandbox; proposal limits do
not bound CPU or memory consumed internally by a malicious strategy.
A real exchange adapter would need acknowledgments, pending cancel reservations,
heartbeat/timeouts, reconnect reconciliation, persistent risk state and verified
liquidation procedures.

## Verification

`tests/invariants/test_risk.py` covers inclusive boundaries, stale data, one-sided
books, independent quote rejection, non-netted outstanding exposure, adversarial
proposal flooding, latched halt behavior, price-jump notional breaches, and 16
additional deterministic stress simulations across all eight regimes. The
existing simulator and strategy integration tests remain unchanged.
