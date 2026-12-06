# Extended mock operational validation (Phase 29D)

Run from the repository root:

```sh
python benchmarks/mock_operational_validation.py
```

Default: 600 observations in a single durable mock session, with a target
wall-clock interval of 50 ms. This is pacing of the test harness, not of an
actual exchange: event timestamps, matching and transport delays remain
virtual, fills are supplied, and the scheduler does not enforce a latency SLO.
The script measures actual elapsed time, exact sample percentiles, scheduling
lateness, iterations exceeding the target, traced Python memory (not RSS),
journal file size after close and restart/reconciliation time. A shorter smoke
run is `--observations 4 --interval-ms 0`. Observations must be even because
normal synthetic inventory acquisition and disposal alternate.

Each observation is checked for funding and complete reconciliation. At the end
of the normal workload the account must be flat, the session halted, and all
orders and reservations resolved. An independent summation of the mock venue's
execution reports verifies balances and detects duplicated execution IDs.
Journal replay must reproduce orders, balances and reservations and reconcile
against the retained in-memory venue. No actual exchange is contacted.

Fault matrix: eight scenarios at each of three virtual command/report latency
pairs: (2,3), (10,10), (25,35) ns. These small values are model parameters,
not network measurements. Lost submissions before/after delivery, lost
cancel, lost retry, partial/full fill during cancellation recovery, cancellation
receipt loss after delivery, and continued disconnection are tested. Recovery
requires a mock-specific full command/report fence. There is no automatic
resubmission or reopening. The last three categories of outcomes are:

- `MOCK_SHUTDOWN_VERIFIED`: connected, reconciled, funded, halted, no working
  orders, no unknown orders, no reservations, zero inventory.
- `NO_GO_RESIDUAL_INVENTORY`: clean order shutdown with remaining inventory.
- `NO_GO_UNRESOLVED_ORDERS_OR_SESSION`: unsafe/unresolved shutdown, including
  continued disconnect. Reservations must not be released without authority.

All 24 trials must match their predeclared expected dispositions (15 clean,
6 residual inventory, 3 unresolved). Passing a negative-path test is not
permission to trade. `actual_live_ready` is deliberately false. No real
funds, credentials, network connectivity, actual Yubi rules, full-duration
competition schedule or profitability claims are involved. No automatic
liquidation is introduced. The benchmark is finite and temporary SQLite files
are removed on completion; the console output may be retained as a receipt.

Do not overwrite the previously verified historical benchmark evidence or
publish provider-restricted data. This is an additive experimental component;
the original submission SHA remains unchanged until an authorized replacement
is evaluated and explicitly submitted.
