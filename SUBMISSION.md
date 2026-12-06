# Problem 3 — Adversarial Market-Making Agent

Candidate Name: Kunal P Jain
Institution & Roll Identifier: VIT Chennai | 23BRS1288
GitHub Repository Link: https://github.com/028kunal/aegis-mm
Target Commit Hash: 828522639bfd7cd5116f41a5e71f8b4ff09f5a89

This identifies the implementation commit; the coordinator receives the exact subsequent report-only commit SHA, avoiding self-reference.

## 1. Problem Definition

Provide passive liquidity while controlling inventory, transaction costs and adverse selection. The agent must generalize to unseen and adversarial markets. Synthetic profitability does not establish live profitability.

## 2. Solution Approach with Use Case

1. Run `python run.py` on CPython 3.11.9 without external packages or downloads.
2. Generate seeded normal, trending, volatile, liquidity-drought, toxic, competitive and mixed market scenarios.
3. Generate causal quotes, independently validate risk, match orders and reconcile the ledger.
4. Inspect the offline terminal; optionally run `python scripts/verify_extension.py` for mock execution and recovery demonstrations.

AEGIS Cost-Aware remains the default. ML candidates remain experimental because historical economic gates failed. Lightweight signals prioritize interpretability.

## 3. User Interface Design

The offline HTML terminal provides five views, playback, filters, PnL, inventory, risk and evidence hashes. It separates synthetic tick-lots from hypothetical historical USD. An operational summary distinguishes saved mock metrics from fresh replay and displays failed readiness conditions.

## 4. System Architecture & Technical Approach

A single-writer price-time-priority book matches at maker price. Integer FIFO accounting uses 10,000 monetary units per tick-lot and doubled integer midpoint marks. Causal EWMA trend, RMS volatility, flow imbalance and negative markout drive inventory skew, spread widening and size. Twice immediate fee-adjusted midpoint edge is `s*(M-2*p)*10000 - 2*p*f`, for side sign, doubled midpoint, price and fee bps. A bounded inventory-reduction exception permits risk reduction. Optional 21-feature logistic/ridge models estimate fill-conditioned economics and direct passive-cycle outcomes, but are not deployed.

The local single-instrument long-only mock runner connects policy, independent risk, durable OMS, simulated transport and independent venue. SQLite write-ahead transactions and a hash-linked event journal reconstruct orders, cash, inventory and reservations. Unknown outcomes retain reservations; mock-fenced reconciliation permits explicit cancellation retries without resubmission or reopening. Actual venue guarantees remain unknown.

## 5. Invariants, Concurrency & Edge Conditions

Positive integer ticks/lots, no duplicate fill accounting, cash/inventory conservation, FIFO, independent outstanding exposure limits, price collars, loss/drawdown halts and stale-sequence protection. Tests cover IOC/partial fills, self-trades, precision, flooding, duplicate reports, cancel races, lost submissions, storage failure, process crashes and reconciliation. New-risk halts cannot eliminate existing inventory risk. Mock recovery requires authoritative drained streams. Residual inventory or uncertain connectivity remains NO-GO.

## 6. Empirical Benchmarks & Performance Metrics

Windows 10.0.26200, Python 3.11.9, i7-1360P (12 cores/16 threads), approximately 16 GiB RAM. 431 tests passed; one-command execution 6.921s. In 648 synthetic holdout/ablation/fee-stress runs (400 steps), primary zero-maker-bps candidate mean +4409.23 tick-lots versus fixed -2858.59 and inventory +1003.95; drawdown 342.33 versus fixed 6664.27; 61/64 positive. Original adaptive mean +4549.11. Four new seed clusters at one maker bps: +3138.54, 29/32 positive, maximum position 21/50. Three-bps primary stress mean -607.86. Two LOBSTER sample instruments (2012-06-21) cost-aware initial replay lost ~$395.97; empirical exploratory gains included directional inventory. Hypothetical fills are not queue-reconstructed or live; sustained historical profitability remains unproven. No L2 candidate qualified; restricted data/results remain local.

The finite paced mock processed 600 observations, 900 accepted orders, 600 supplied fills and 8,406 journal events in 30.255s. Processing p99 68.27ms; 231/600 exceeded 50ms; restart/reconcile 3.35s. All 24 expected fault outcomes matched: 15 flat shutdowns, six residual-inventory NO-GO, three unresolved-session NO-GO. These are not exchange latency or profitability evidence.

## 7. Trade-Off Analysis & Scalability Limits

400 to 4,000 sequential steps: throughput 7715 to 5316 steps/s; quote p99 16.5 to 40.4µs; traced peak 0.465 to 4.653 MiB. Matching `submit` and FIFO `_apply` dominate measured self-time at 10×. Propose incremental depth, deque lots, streamed traces and symbol sharding with serialized portfolio risk. Synchronous journal durability trades latency for recovery; batching requires explicit persistence guarantees. No measured concurrent exchange capacity, automatic emergency liquidation or actual tournament API integration; full-duration endurance unverified.

## 8. AI Assistance Audit Log

ChatGPT (GPT-6.2) and Deep Research assisted research, code, tests and documentation; candidate ran Windows checks. AI-generated floating midpoint lost half ticks beyond `2**53`; exact doubled integer marks and regression tests fixed it. Lost-cancel fault tests also exposed working orders despite a halt; explicit mock-fenced recovery and cancellation retries corrected the demonstrated cases. See `docs/AI_AUDIT_001.md` and `docs/EXTENSION_CLOSEOUT.md`.
