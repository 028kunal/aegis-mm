# Queue-aware research closeout

The L2 branch is optional research, separate from the default AEGIS Cost-Aware synthetic engine and original LOBSTER results. It is not a live exchange adapter or validated deployable trading policy. Keep the public sample offline and dependency-free.

## Architecture and evidence boundaries

* `l2_ingest`, `l2_stream`: anchored checkpoints, exchange IDs, native timestamps, exact decimal atoms; reject invalid coverage, conflicting snapshots or missing trades. Older August 2025 initialization attempt was superseded by the November 2026 plan for snapshot availability, before observing PnL.
* `l2_features`, `quote_ev`: causal microstructure features, fill-conditioned markouts, sparse-bucket support and fee-adjusted quote scoring. Zero quotes is a legitimate economic abstention, not trading success.
* `queue_replay`, `l2_portfolio`: conservative queue assumptions without cancellation credit, delayed activation/cancel, partial fills, exact FIFO, long-only funded spot reservations and multi-level terminal liquidation. Ambiguous marketable orders are quarantined; the simulation is not a guaranteed lower bound on actual PnL. Market impact, queue priority in a real exchange, exchange-specific fee tiers and transport are unverified.
* `l2_cycle`, `l2_expanded`: fixed passive-cycle policies evaluated with matched baselines, no-trade control, terminal-liquidated PnL, daily coverage and predeclared nomination gates. Capital/inventory reset hourly. This is calibration, not independent evaluation. Reject candidates that fail the gates; do not tune repeatedly on the same dates or promote on the basis of tiny marked profits.

## Optional local reproduction

Read and accept the provider terms at https://www.cryptohftdata.com/terms before any acquisition or derived report use. The free data is intended for personal/internal research; do not publish raw data, calibrated cells, derived JSON, terminal logs or HTML without appropriate permission. Public code and synthetic fixtures are separate. Preserve the local report, even when no candidate qualifies.

After installing the pinned optional decoder (`python -m pip install --only-binary=:all: -r requirements-l2.lock`), set `PYTHONPATH=src` (PowerShell: `$env:PYTHONPATH = "$PWD\src"`). Run `python benchmarks/l2_checkpoint_probe.py --max-mib 256 --max-decoded-mib 512 --accept-personal-research-terms`, then the documented calibration workflow in [expanded screen](L2_EXPANDED_SCREEN.md). The fixed November 1–3, 2026 calibration is distinct from November 4–5 development and November 6–10 holdout. Do not access holdout without a qualified frozen candidate. The optional expanded screen can take substantially longer than the mandatory sample command and is not part of it.

After a completed expanded screen, `python scripts/review_l2.py --accept-personal-research-terms` independently recomputes saved summary and candidate gates, reconciles integer inventory and marked PnL, checks the original replay source signature, per-hour receipts and accepted input hashes, and writes `data/raw/crypto_l2/local_calibration_review.html`. It does not replay the exchange or independently establish the truth of the original fills. The HTML is local-only and must not be submitted without permission. A source signature mismatch blocks the review, rather than silently treating a changed implementation as the measured one.

## Release decision

Retain the default research strategy and original public synthetic benchmarks; do not claim live or sustained historical profitability. Keep optional data research and its failures available locally. Any future candidate needs a new, predeclared development process, a genuinely independent holdout, realistic account-specific costs and independent live/paper-execution reconciliation. Tournament connection remains blocked by missing venue specifications. Do not put funds at risk based on simulated results.
