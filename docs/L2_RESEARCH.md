# Queue-EV research extension — first delivery

This additive patch follows the supplied AEGIS-MM production-oriented research plan. It does not replace the existing default strategy or revise previous reports. No live trading or credentials.

## Data acquisition and boundaries

Source: https://www.cryptohftdata.com/docs/rest-introduction and https://www.cryptohftdata.com/docs/rest-orderbook, https://www.cryptohftdata.com/docs/rest-trades. The published REST examples use `/download?file=...parquet.zst`; the supplied report's `/v1/download` and `.parquet` example differs. The actual endpoint has not been exercised in this development environment (DNS unavailable).

Frozen planned split, UTC, Binance spot BTCUSDT: August 1–3 2025 calibration; August 4–5 development; August 6–10 untouched holdout. These dates are chosen before inspecting data or PnL, not on performance. Full acquisition is 480 hourly files (two types per hour); start with only August 1 hour 20 (two files), a subset of calibration. Do not acquire/evaluate holdout until development configuration is frozen. The plan does not assert all files exist. No fallback dates may be substituted based on profitability.

Read https://www.cryptohftdata.com/terms first. The data is restricted to personal/internal research; do not distribute raw data, converted events or data-derived dashboards/reports without appropriate permission. `data/raw/.gitignore` already excludes the local cache. Keep any future restricted outputs local; seek permission or switch to a source with suitable submission rights. Code and synthetic fixtures are independent of provider data.

`python benchmarks/l2_acquire.py --stage probe --max-mib 256 --accept-personal-research-terms` downloads only the initial pair, checks signature and records size, source URL and SHA-256. It checks actual streamed bytes against the total cache cap, not just Content-Length. Signature checks do not establish valid Parquet, completeness, sequence continuity, or exchange ordering. Next gate: inspect actual Parquet schema and row grouping, choose pinned optional decoder dependencies separately, validate timestamps and exchange-specific sequence ranges. Do not use normalized sequence IDs as proof of raw feed continuity. The native mandatory sample run remains dependency-free and offline.

## Implemented foundations

- `l2.py`: immutable sorted depth; atomic grouped absolute updates; normalized sequence continuity, no duplicate price updates and no crossed book; faulted segment cannot silently resume.
- `queue_replay.py`: one passive order per side, displayed queue captured at activation observation, no cancellation credit, exact-price opposing trades only, bounded partial fills, pending/cancel-pending position reservations, conservative timestamp tie rules. An ambiguous marketable order is quarantined and counted; a downstream evaluation must flag such sessions as execution-ambiguous, not infer a fill or claim that cancelling removes adverse selection. This is a deliberately restrictive execution assumption, not a universal lower bound on PnL. The queue component is not yet connected to the full independent RiskGate or ledger; the caller must record fills and handle spot cash/inventory funding. Signed position tests are abstract tick-lot tests, not assertions about shorting spot crypto.
- Terminal liquidation: exact ledger-unit estimates consume visible levels in priority order, charge taker fees, never mutate existing account, return no flat PnL if depth insufficient. Price/quantity scales must be set from actual instrument metadata before expressing PnL in USDT.

The next phase is schema normalization and causal replay wiring, then fill-conditioned calibration and expected-value strategy. Do not make a profitability claim from the current patch. Planned tests include disjoint day splits, identical tape and costs for baselines, funded spot account, risk gate, quantity-weighted markouts, liquidation, nontrivial two-sided execution and fresh-day holdout. Fee assumptions are experimental, not asserted exchange-account rates.

Research references: https://github.com/nkaz001/hftbacktest (queue/latency design inspiration, no copied code), https://arxiv.org/abs/1105.3115 (inventory), https://arxiv.org/abs/1011.6402 (OFI), https://arxiv.org/abs/1512.03492 (imbalance). Original implementation, AI-assisted; tests are controlled fixtures, not external market evidence.
