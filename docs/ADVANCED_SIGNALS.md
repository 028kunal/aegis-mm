# Advanced research: causal signals (phase 21)

The frozen submission and historical rejection remain unchanged. This additive research package is separate from the original L2 source-signature glob; it does not modify the original feature extractor, replay, model or dashboard. It makes no profitability claim and is not used by the default quote policy.

## Rationale

Prior calibration did not identify a viable BTCUSDT passive cycle after assumed costs. Rather than further optimize entry discounts on those outcomes, test continuous, fill-conditioned prediction with market-state signals. Relevant research: Cont, Kukanov and Stoikov, *The Price Impact of Order Book Events* (DOI 10.1093/jjfinec/nbt003); Lehalle and Mounjid, *Limit Order Strategic Placement with Adverse Selection Risk and the Role of Latency* (DOI 10.1142/S2382626617500095); Kolm, Turiel and Westray, *Deep Order Flow Imbalance* (DOI 10.1111/mafi.12413). These motivate features, not a verified edge for this venue.

## Feature contract

- 21 finite continuous inputs for a proposed observed price level: spread, signed microprice, signed distance from midpoint (positive for passive discounts), log queue-size/quote-size ratio, rank, side, three signed depth imbalances and four signals at each of three half-lives.
- Rank-matched normalized OFI over up to ten common levels, weighted by reciprocal rank. This is a heuristic rank-based L2 measure; changes in ranks are not identified order cancellations. Depth imbalance uses common levels at depths 1, 5 and 10.
- Half-lives 250 ms, 1 s and 5 s; time-decayed OFI event average, signed volume ratio, square-root decayed squared midpoint returns, decayed signed return sum. The latter two are not annualized forecasts. Integer midpoint differences precede float division.
- Bounded accumulator state, single writer, immutable feature frame. Strict normalized depth and trade continuity; equal-time trade-before-depth convention. Exclude pre-anchor trades; reset on depth gaps >2 s and require 5 s warmup. These are research assumptions, not measured optimal settings.

## Audit

`python benchmarks/signal_audit.py --accept-personal-research-terms` uses only the existing verified pilot receipts and the three noon UTC calibration hours (Nov 1–3). No downloads, no fitting, no holdout, no raw or derived data redistribution. It samples the first warm depth per second and vectors for available ranks 0, 1, 4 and 9 on both sides; skipped levels and warmup are counted. All hourly stream rows and coverage must reconcile. Feature ranges are written only to ignored `data/raw/crypto_l2/signal_feature_audit.json`. The default `python run.py` remains dependency-free and exercises synthetic tests.

## Next gates

Construct non-overlapping-in-time quote-trial features and fill-conditioned economic labels on calibration data only; handle partial fills, missing labels, cancel races and ambiguity explicitly. Compare regularized interpretable fill and edge models against unconditional and existing bucket estimates using chronological splits. Select parameters before accessing development/holdout, and never tune on holdout. Test shared-liquidity funded portfolio economics and stress assumptions before any promotion. No actual venue or tournament order transmission is enabled.
