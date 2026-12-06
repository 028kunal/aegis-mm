# Additive research and execution extension — closeout

The original submission baseline is `628edb5b5bc45d12b207632c75d38321cd13fe57`. This document describes the extended implementation. The extension must be committed and the final report prepared before it can be supplied as a replacement; the original SHA remains a recovery point. Only submit a replacement when permitted and before the cutoff. The dashboard includes a clearly labeled saved mock summary; it does not rerun the paced benchmark.

## Research decisions

Retain AEGIS Cost-Aware as the default research candidate. The advanced causal
features, fill-conditioned models, learned quote policy and direct-cycle
learner are optional research, not default deployed models. No historical
candidate was promoted; the independent historical holdout remains reserved.
Do not repeatedly tune on the same dates or interpret zero trading as success.
Provider-restricted inputs, learned coefficients, derived results and reports
remain local; this document contains no provider-derived numerical results.
See `ADVANCED_SIGNALS.md`, `QUOTE_LEARNING.md`, `LEARNED_PORTFOLIO.md`,
`DIRECT_CYCLE_LEARNING.md` and `L2_CLOSEOUT.md` for methodology and boundaries.

## Execution architecture

Causal market observations -> existing cost-aware policy -> configurable mock
session policy -> independent funded risk checks and durable single-writer OMS
-> simulated transport -> independent in-memory venue -> execution reports ->
financial reconciliation. SQLite transactions and a hash-linked journal allow
client restart reconstruction. Ambiguous outcomes retain reservations and
block new orders; explicit mock-fenced recovery can confirm absence or retry
cancellation. No automatic resubmission or reopening. A hash chain detects
ordinary corruption; it is not a cryptographic proof against an adversary able
to rewrite the whole database. See the LIVE_* and MOCK_* documents.

## Candidate-reported Windows verification (CPython 3.11.9)

Phase 29D terminal output: 431 passing tests (4.339 s), full sample evaluation
6.531 s. The 600-observation local paced mock accepted 900 orders, independently
reconciled 600 supplied fills and 8,406 journal events. Elapsed 30.255 s;
19.83 observations/s; p50 43.30 ms, p99 68.27 ms, max 82.56 ms. 231 of 600
iterations exceeded the 50 ms processing target. Peak traced Python memory
1.72 MiB (not RSS); journal 1,810,432 bytes; restart/reconcile 3.349 s.
These are measured local synthetic workload results, not venue latencies.
All 24 predeclared fault outcomes matched: 15 verified flat shutdowns,
6 residual-inventory NO-GO and 3 unresolved-session NO-GO. Passing a fault
expectation does not imply the corresponding risk disappeared. Normal mock
shutdown was flat and reconciled. The benchmark is finite, not full-duration
competition endurance. Hardware and storage conditions affect timing.

## Reproduction and boundaries

`python scripts/verify_extension.py` checks the expected source and saved
public evidence hashes (normalizing CRLF/LF), runs `python run.py`, four mock
demonstrations and a short operational smoke with all 24 fault trials. It does
not inspect ignored data or prove the absence of other files; inspect staged
paths independently before any commit. It does not re-run the 600-observation
paced benchmark, which can be reproduced separately via
`python benchmarks/mock_operational_validation.py`.

Actual Yubi API/rules, credentials, network execution, real venue authority,
full-duration endurance, automatic emergency liquidation, multi-instrument
risk and complete historical/live feature parity remain unverified or absent.
The mock's complete order history and drained-queue fence cannot be assumed
for an actual venue. Sustained historical profitability is unproven. No live
orders are authorized. Prioritize correct venue-specific semantics, measured
latency, and independent out-of-sample testing before any real deployment.

## AI assistance and genuine limitation

ChatGPT (GPT-6.2) and Deep Research assisted architecture, implementation,
tests, research and documentation; candidate executed Windows validation.
The initial execution extension could halt but leave a working order after a
lost cancellation. Phase 29B fault tests detected the problem: the halt did
not establish terminal order state or authorize reservation release. Phase
29C introduced explicit mock-fenced absence confirmation and controlled
cancellation retries. The candidate verified 16 recovery tests and three
mock recovery demonstrations; Phase 29D preserved negative outcomes when
inventory or session state remained unresolved. This fixes the demonstrated
mock cases, not the general problem of real exchange failure recovery.
