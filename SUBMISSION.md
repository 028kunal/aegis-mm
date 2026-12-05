# Problem 3 — Adversarial Market-Making Agent

Candidate Name: Kunal P Jain
Institution & Roll Identifier: VIT Chennai | 23BRS1288
GitHub Repository Link: https://github.com/028kunal/aegis-mm
Target Commit Hash: 1788791cb57c00fe386e97a9247f8951bf60331d

The hash above identifies the verified implementation commit preceding this report-only commit. The final repository SHA is supplied separately to the campus coordinator to avoid a self-referential commit hash.

## 1. Problem Definition

Provide passive two-sided liquidity while balancing spread capture against inventory exposure, transaction costs and adverse selection. A robust agent should operate causally, reject unsafe quotes and generalize beyond development scenarios. Synthetic profitability is not equivalent to live profitability.

## 2. Solution Approach with Use Case

1. Run `python run.py` on CPython 3.11.9; no external packages or data are necessary.
2. Replay seeded normal, trending, volatile, liquidity-drought, toxic, competitive and mixed markets.
3. Construct causal observations, score adaptive passive quotes, validate risk independently and match admitted orders.
4. Reconcile accounting and inspect the generated offline terminal. Optional historical replays use hypothetical execution; they are not live trading.

AEGIS Cost-Aware is the general-purpose candidate; online-adaptive, selective-edge and empirical models remain experimental. Interpretable signals avoid heavyweight training.

## 3. User Interface Design

The offline HTML terminal offers five views, filters, playback, price/PnL/inventory charts, risk diagnostics and report hashes. It clearly separates synthetic tick-lots from hypothetical historical USD and displays losses. The validation view reconciles 40 fresh traces and selected saved reports, showing measured margins and failed/unverified diagnostic checks.

## 4. System Architecture & Technical Approach

A single-writer limit order book enforces price-time priority. An exact integer FIFO ledger uses 10,000 monetary units per tick-lot and doubled integer midpoint marks. Observations exclude future flow and hidden scenario labels. A bounded EWMA estimates trend, RMS volatility, flow imbalance and negative markout toxicity. Inventory shifts the quote center; volatility and toxicity widen spreads; order sizes adapt to exposure. The fee wrapper evaluates twice immediate net midpoint edge as `s*(M-2*p)*10000 - 2*p*f`, with side sign `s`, doubled midpoint `M`, quote `p`, and fee bps `f`. A bounded inventory-reduction exception permits risk reduction. This is a research-inspired heuristic, not a closed-form optimum. A quote-only adapter and caller-driven freshness watchdog provide a venue-independent interface, not tournament connectivity.

## 5. Invariants, Concurrency & Edge Conditions

Single-writer sequencing, positive integer ticks/lots, maker-price fills, self-trade prevention, no duplicate fill accounting, conserved inventory and cash plus fees, FIFO reconciliation, and non-netted outstanding exposure limits. Risk checks price collars, notional, position, stale sequences and loss/drawdown halts. Tests cover partial/IOC fills, cancellation authorization, crossed books, precision, adversarial order flooding, latency and replay determinism. Halts do not eliminate open-position market risk. The release runner tests before generating samples: 269 tests passed in 3.296s; total execution 5.969s on Windows.

## 6. Empirical Benchmarks & Performance Metrics

Windows 10.0.26200, Python 3.11.9, i7-1360P, 12 cores/16 threads, ~16 GiB RAM. 648 synthetic holdout/ablation/stress runs, 400 steps each, completed in 37.59s. Primary holdout: eight seeds across eight regimes, zero maker bps. Candidate mean net PnL +4409.23 tick-lots versus fixed -2858.59 and inventory +1003.95; mean drawdown 342.33 versus 6664.27; 61/64 positive. Original adaptive mean was +4549.11. Paired candidate-minus-inventory bootstrap interval [3229.14,3588.19] (eight seed clusters). Four new confirmation seeds at one maker bps: +3138.54 mean, 29/32 positive, max position 21/50. Toxic regime mean +31.75 versus inventory -4512.50 (eight seeds, zero maker fees); three-bps stress mean -607.86. Two 2012 NASDAQ sample instruments: cost-aware original replay lost ~$395.97. Empirical candidate +$53.84 over three windows/34 shares, with Apple gains entirely open directional PnL. LOBSTER fills are hypothetical, not queue-reconstructed or live. No sustained historical spread-capture claim. Online adaptation (128 paired synthetic runs) improved 3-bps mean PnL from 716.91 to 813.95, but lowered 1-bps mean PnL and remained historically net negative.

## 7. Trade-Off Analysis & Scalability Limits

400 to 4,000 sequential steps: 0.0519s to 0.7524s median, 7715 to 5316 steps/s, quote p99 16.5 to 40.4 µs, traced peak 0.465 to 4.653 MiB. Matching `submit` and FIFO `_apply` lead self-time at 10×. Propose incremental depth, deque lots, streaming traces and single-writer per-symbol sharding with serialized portfolio risk. Throughput retention was 68.9%; no measured concurrent exchange capacity. Retained history favors auditability over bounded memory. Original LOBSTER replay omits queue position and cancellation latency; the separate optional L2 research pipeline models conservative queue-ahead, delayed cancellations, funded spot reservations, conditional fill markouts and depth-based liquidation. Ambiguous fills and market impact remain unresolved. No L2 candidate qualified; holdout untouched; restricted results stay local.

## 8. AI Assistance Audit Log

ChatGPT (GPT-6.2) and ChatGPT Deep Research assisted literature review, architecture, coding, tests and documentation. Its initial float midpoint rounded away half ticks beyond `2**53`; exact doubled integer marks and regression tests corrected accounting. Initial historical zero fee-buffer configuration also ignored percentage costs; an integer fee-aware wrapper and comparative experiments addressed that weakness. See `docs/AI_AUDIT_001.md` and `docs/COST_AWARE.md`. Failed hypotheses remain recorded.
