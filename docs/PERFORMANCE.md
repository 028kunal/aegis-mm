# Performance and scaling evidence

Run `python benchmarks/performance.py` with `src` on PYTHONPATH. No network or dependencies beyond Python 3.11 standard library are required. Quick mode produces a separate smoke report. Full results are written atomically to `results/performance.json`.

## Methodology

- AEGIS Cost-Aware at 1 bps maker fee, seed 2027, mixed regime, 400 and 4,000 sequential market steps, same generator and configuration otherwise. Warm-up excluded. Three fresh independent repetitions, median wall-clock duration, no profiling or allocation tracing during throughput measurement. Full result digest must be identical across repetitions and instrumentation runs. Timing excludes the digest calculation.
- Separate runs measure nearest-rank p50/p95/p99/max strategy quote-call wall time, including timer overhead, not exchange round-trip or complete per-event latency. The count excludes risk-halted steps. Separate `tracemalloc` run reports Python allocation peak, not RSS. Separate cProfile run ranks project functions by self time; its times include instrumentation effects.
- The 10x test scales session length, not simultaneous instruments or live arrival rate. It does not prove performance for all workloads or arbitrarily large sessions.

## Measured bottlenecks and remediation

The preliminary Linux Python 3.13 run measured about 0.060 s and 0.601 s for 400 and 4,000 steps (10.03x elapsed, 9.51x traced peak allocation; approximately 6,676 and 6,656 steps/s). `OrderBook.submit`, `ledger._apply` and `Simulator.run` ranked highest by project self time at 4,000 steps. Use the target Windows report for final claims, not these illustrative development-environment timings.

- Matching: repeated order construction/cancellation and snapshots; maintain one writer per instrument, update depth incrementally and batch independent event ingestion. Preserve price-time priority; replay regression tests before replacing primitives.
- FIFO: `_apply` traverses and copies open lots; unbounded external participant inventories can make cumulative work superlinear in prolonged directional sessions. Use internal deques with incremental cost-basis accounting, publish immutable snapshots only when needed, preserve atomic two-counterparty transitions and reconciliation tests.
- Memory: ledger retains fill IDs and events; simulator retains step records. Stream trace to durable append-only storage, checkpoint state and use durable unique session/fill keys for deduplication rather than unsafe history eviction. Bounded in-memory metrics buffers are possible when the full trace is persisted.
- Multi-instrument scale: shard by symbol with single-writer exchange state, partition workloads across processes, use an independent serialized portfolio exposure allocator if risk is shared. This is a proposed architecture, not a tested production deployment. Do not parallelize mutations to the same book without defining ordering semantics.

## Post-selection synthetic confirmation

Strategy choice was made after the original holdout, so freeze it before testing seeds 1201, 1213, 1223 and 1237. Evaluate all eight regimes, 400 steps, initial reference 12,500 ticks, mixed regime length 53, 1 bps maker fee, five fixed strategy variants (160 runs). No parameter search. Four seed clusters make bootstrap intervals descriptive rather than strong population inference. This is a new seed set from the same synthetic generator, not an external market dataset. Historical losses remain reportable and must not be hidden.
