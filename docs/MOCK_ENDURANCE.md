# Phase 29B: local mock operational diagnostics

Run `python benchmarks/mock_endurance.py` from repository root. The default
workload runs 20, 100, and 200 observations (1x, 5x, 10x **workload length**, not
arrival rate). Optional `--base` is bounded to 2–100. Each run uses a fresh
local SQLite journal in a temporary directory, a virtual clock, the cost-aware
strategy, and an independent in-memory mock venue. Fills are explicitly supplied
for protocol testing, not derived from market flow. Every iteration checks
funding, outstanding orders, reservations and full account reconciliation. The
final state is reconstructed from the journal and compared with saved state.

Metrics: actual wall-clock time, iteration latency nearest-rank percentiles,
observations per second, peak traced Python allocation (not total process RSS),
SQLite file size after recovery, journal event count before recovery, and replay
time including recovery halt persistence. Iteration latency covers market,
execution and cancellation operations, not isolated strategy latency or network
round trips. Measurement includes tracing and synchronous durable writes. The
history retained by OMS and venue grows with order/report count; no claim of
bounded total memory or production latency is made.

The monitor is read-only: a temporary mismatch during transport is normal and
must not itself latch a halt. `shutdown_clean` requires account equality, drained
commands/reports, no remaining orders, no unknown outcomes and no reservations;
`flat` separately requires zero inventory on both sides. A clean order shutdown
is not sufficient for live readiness. The benchmark is a finite workload, not a
wall-clock full-duration tournament soak or actual network burst test.

Fault checks: stale data, sequence gap, ambiguous submit lost before acceptance,
and cancellation lost during disconnection. The first two are expected to close
all orders in this mock. The last two are expected to halt, retain reservations,
and report unresolved state. A lost cancellation can leave a live remote order
with no safe automatic retry path. Do not reopen or assume flat risk; the next
step needs authoritative order status and explicit cancellation recovery, then
reconciliation. Never infer cancellation from an absent acknowledgment. The
benchmark succeeds when these failures are accurately exposed, **not** because
all operational scenarios are resolved. No real venue/API or funds are used.
