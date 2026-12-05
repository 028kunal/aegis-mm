# Queue-EV calibration probe (experimental, personal research only)

This patch implements a causal quote-labeling and frozen state-bucket scoring foundation, not an integrated multi-order portfolio backtest. Keep the original synthetic/LOBSTER evidence and default unchanged. The source design follows the supplied AEGIS-MM production research plan, Cont et al. (arXiv:1011.6402), and the queue-position/latency considerations documented by HftBacktest (https://github.com/nkaz001/hftbacktest). Implementation is original; no external project code copied.

## Reproducible first experiment

After the November 1 2026 20:00 UTC checkpoint probe passes:

```
python run.py
python benchmarks/l2_calibrate.py --accept-personal-research-terms
```

The optional PyArrow 21.0.0 decoder is already pinned in requirements-l2.lock. No network access in calibration. It reads exactly the two cached `.parquet` files, verifies size/hash/schema, checks native update/trade continuity again, and requires the successful checkpoint receipt. Local report: `data/raw/crypto_l2/queue_ev_calibration_probe.json`. Do not publish raw data, derived reports or dashboards without the provider's permission. The untouched later days are not accessed. The probe cannot establish daily profitability.

## Mechanics and assumptions

Full visible maps and bounded lazy heaps reconstruct top 10 levels, avoiding sorting the entire book per message. Prices and quantities are exact 1e-8 atoms, not exchange tick or lot rules. Each hour is independently anchored; subsequent conflicting/discontinuous snapshots stop the run. The merge uses collector receive timestamps, trade-first ties; this is not true exchange event order or measured round-trip latency. Causal features use trailing one-second OFI, trade imbalance and realized volatility, plus instantaneous BBO imbalance, weighted midpoint and spread. The state bucket contains side, level rank, side-aligned pressure, volatility and queue/size ratio. These fixed design cutoffs are not learned or optimized.

After 5 seconds of warm-up, sample every 10 seconds at the next book observation. Four independent counterfactual orders (best and second visible price level on each side), 0.001 BTC each, 1 ms assumed entry/cancel latency, 1 s quote lifetime, zero cancellation queue credit. Activation occurs on the first eligible depth observation. Equal-time trades cannot fill a newly activated order. Only contra-side exact-price trade volume consumes the queue and fills; marketable ambiguities are quarantined. Cancellation requests use a scheduled timer and fills at the exact acknowledgment deadline remain possible. Quote price and size are hypothetical; exchange lot/notional filters and spot funding are not verified. Independent trials may use the same market trade and are NOT simultaneous portfolio fills.

Labels are quantity-weighted signed midpoint markouts at 100 ms, 1 s and 5 s after each fill. They also estimate flattening the individual fill by walking the then-visible ten opposite levels; no extrapolation if depth is insufficient. Maker and taker fees are each assumed 1 bps, not historical account fees. Missing labels or observation delay beyond 250 ms are explicit. Exit labels are not realized cash profit. No trade yields zero measured attempt EV. A trial with missing labels or marketability ambiguity is not silently converted into a proven fill; the report exposes these cases, and the model refuses missing-label groups and groups with >10% ambiguous attempts. The conservative fill model can undercount fills.

The frozen scorer requires at least 30 local attempts and 10 fill attempts, as well as sufficient same-side/rank prior support. Shrink fill fraction and conditional net edge separately toward their same-side/rank priors with weight n/(n+30). EV per offered notional is shrinkage-adjusted filled fraction times (conditional net exit edge minus supplied inventory penalty). Reject if EV <= 0.1 bps; no quote is a valid output. Observations are dependent and no confidence intervals are claimed from this probe. A positive bucket is an in-sample diagnostic only. Model selection is not tuned on evaluation days. Markout is not yet a paired round-trip execution model.

## Next integration gate

Check label support, ambiguity, missingness, throughput and adverse markouts first. Expand to predeclared calibration days, then freeze model, settings and fee/latency assumptions. Implement a common portfolio replay with independently enforced funding, outstanding-order limits, exact ledger reconciliation, shared liquidity, latency stress, terminal liquidation and no-trade baseline. Compare matched strategies on development days, freeze once, and evaluate untouched November 6–10. No claims of live connectivity, verified spot feasibility or historical profitability until supported. The core offline `run.py` remains dependency-free.
