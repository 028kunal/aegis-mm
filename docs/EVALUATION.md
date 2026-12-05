# Frozen evaluation protocol

The original historical and cost-aware historical results are development diagnostics: both reuse the first 30,000 aligned events of each stock. Preserve both reports, including losses. No live profitability claim. The historical model is strict-through, one-event lifetime, no queue reconstruction, marked terminal inventory.

`python benchmarks/holdout.py` uses eight new predeclared seeds in each of eight synthetic regimes, six strategies (including identically cost-wrapped controls), 400 steps/run, 0 bps maker fee, 1 bps taker fee. A separate stress set uses four disjoint seeds, 1 and 3 bps maker fees, 37-step mixed-regime periods, 15,000 initial reference ticks. No parameter changes after seeing the holdout; if parameters change, freeze new untouched seeds and label the prior holdout exploratory. `--quick` is not final evidence.

The three partial ablations zero the toxicity spread weight, trend forecast weight, or volatility spread weight separately. Other uses of those signals (sizing, inventory adjustment, etc.) remain. Each is compared on identical tapes to the full cost-aware strategy. Paired PnL differences are averaged within seed and bootstrapped over seeds (2,000 resamples, fixed random seed); small-sample intervals are descriptive, not guarantees. Equal regime weights are an experimental choice, not an estimate of real-world regime frequencies.

All strategies use identical risk and fee settings within a case. Report net and gross PnL, fees, drawdown, volume, participation, informed volume fraction, markout, maximum position and halts. An agent that never trades must not be characterized as successful solely because it avoids losses. Terminal inventory is marked, not liquidated. Latency and throughput are evaluated separately; wall-clock timing is not a financial replay input.

Synthetic holdout shares the generator family with development; different seeds are not independent real-world validation. Stress tests do not establish deployment safety outside the stated model. The data provider is optional for the offline evaluation path.
