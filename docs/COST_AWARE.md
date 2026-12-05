# Venue cost diagnostic and candidate v2

The initial historical replay on AAPL and AMZN (2012-06-21, first 30,000 aligned events per symbol) produced negative marked-to-market net PnL for all three policies. The adaptive policy had the smallest observed maximum inventory on both instruments but the worst combined net PnL. It incurred USD 148.40 in fees and had negative gross PnL too. Both prefixes have been observed and are development data, not final holdout evidence. Preserve `results/historical_replay.json` unchanged.

## AI assistance audit supplement
The AI-generated historical benchmark configured `fee_buffer_ticks=0` despite charging 1 maker basis point. This mismatch was detected from actual replay results and inspection of `benchmarks/historical_replay.py`. The fixed tick spread can be smaller than a percentage-of-notional fee at a high stock price. This is a strategy-design weakness, not a ledger accounting error. The remedy is an additional independently tested policy wrapper, with original policies retained. It is not a claim that fees explain every loss or that the candidate is profitable.

## Exact per-share edge
Let `M = bid + ask` (twice midpoint, in ticks), `p` the quote price, `s` the side sign (+1 buy, -1 sell), `S=10000`, and `f` the maker fee in basis points. Twice immediate net midpoint markout in ledger units is `s*(M-2*p)*S - 2*p*f`. Require this to be at least `2*edge_ticks*S` (default one tick of net edge). Solve the inequality for the largest allowable buy and smallest allowable sell using exact floor/ceiling integer division. Quotes stay passive; suppress out-of-collar prices. A configurable inventory-reducing exception allows sacrificing immediate edge to reduce exposure, with total exception quantity capped by initial absolute inventory. The independent risk gate remains authoritative. The bound is an immediate midpoint edge at quote time, not a future markout guarantee. Fills may occur at later, worse prices or inventory may continue losing value.

## Evaluation
Run `python benchmarks/cost_aware_replay.py --rows 30000` with PYTHONPATH=src and both local historical ZIPs. Compare originals and cost-wrapped variants of all three strategies, with identical events, fees and risk policies. The wrapper is deliberately available to all baselines to distinguish the effect of fee awareness from that of the adaptive signals. Report gross/net PnL, fees, drawdown, volume and position. No parameter search on these historical prefixes. Future untouched chronological windows and synthetic seeds will be evaluated separately. Low or zero trading volume is not evidence of competitiveness.

## Limits
L1 strict-through, one-event quote lifetime, hypothetical fills, no queue reconstruction or endogenous price impact. Synchronous cancels. Neither the original nor the new candidate has demonstrated live profitability. No production or tournament compatibility claim is made.
