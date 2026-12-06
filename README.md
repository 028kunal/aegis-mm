# AEGIS-MM

**Adaptive Adversarial Market-Making Engine** · Yubi Engineering Campus Challenge · Problem 3

A deterministic, single-instrument market-making research system with exact accounting, independent risk admission, adversarial simulation, historical replay and an offline research terminal. The selected general-purpose policy is **AEGIS Cost-Aware**. This is a research prototype; no live orders are sent.

## Quick start

Prerequisite: CPython **3.11.9** (reference runtime). No third-party Python packages, credentials, downloads or GPU are required for the sample run. From the repository root:

```sh
python run.py
```

This runs all tests, generates 40 deterministic sample sessions and writes `results/dashboard.html`. Open that file in a browser. The command fails on a test failure or timeout and has a 175-second subprocess budget. Extended Windows verification: 431 tests passed; 6.921 seconds end-to-end (candidate-reported final consolidated run). The native Windows run is the verified release path. `requirements.lock` is intentionally empty and `.python-version` pins the interpreter; this is the canonical source-run path.

Optional Docker (requires Docker and access to its base image; not tested on the candidate laptop):

```sh
docker build -t aegis-mm .
docker run --rm aegis-mm
```

The Dockerfile uses an exact Python patch tag; the tag is not digest-pinned. The native pinned-runtime path does not require Docker. The image runs as a non-root user. The reference interpreter version is for reproducibility, not a claim of current security support.

## Extended execution and research

The extended release includes causal 21-feature research models, a funded single-instrument mock OMS, deterministic transport, independent mock venue, durable SQLite journal, recovery fencing, configurable tournament policy and monitoring. AEGIS Cost-Aware remains the default; the experimental ML strategies did not qualify for independent historical evaluation. No real orders are authorized.

```sh
python scripts/verify_extension.py
```

This checks source hashes, runs the sample evaluation, four mock demonstrations and 24 fault trials. For the finite paced workload use `python benchmarks/mock_operational_validation.py` with `PYTHONPATH=src` (see commands below). Candidate-reported Windows results: 600 observations, 900 accepted orders, 600 supplied fills, 8,406 journal events, 30.255s elapsed, p99 68.27ms, 231/600 iterations above 50ms. Of 24 expected fault outcomes, 15 were flat clean shutdowns, six residual-inventory NO-GO and three unresolved-session NO-GO. Full-duration endurance and actual Yubi integration remain unverified. See [extension closeout](docs/EXTENSION_CLOSEOUT.md) for architecture, limitations and audit.

## Architecture

```mermaid
flowchart LR
    A[Seeded market tape / historical events] --> B[Venue state and causal observation]
    B --> C[Market-making policy]
    C --> D[Independent risk gate]
    D --> E[Order book / hypothetical replay fills]
    E --> F[Exact FIFO ledger]
    F --> B
    F --> G[Metrics and evidence reports]
    G --> H[Offline research terminal]
```

The synthetic venue processes events in a single writer: refresh liquidity, construct an immutable observation, request passive quotes, independently validate exposure, match incoming flow, update both counterparties' ledgers and mark to the next reference. Private future flow, regime labels and informed-trader identities are excluded from the policy input. Price-time priority, partial fills, self-trade prevention and IOC/post-only semantics are explicit. Historical replay uses a different, conservative strict-through hypothetical fill model.

| Module | Responsibility |
|---|---|
| `domain`, `order_book` | Validated tick/lot contracts and deterministic matching |
| `ledger` | Integer cash, FIFO lots, fees, duplicate-fill detection and reconciliation |
| `market_tape`, `simulator` | Seeded adverse market scenarios, competing liquidity and independent event paths |
| `strategy`, `cost_aware` | Fixed/inventory baselines, causal adaptive policy and exact fee-aware edge floor |
| `risk`, `adapter` | Independent risk admission and optional quote-only venue boundary |
| `historical`, `edge_replay` | Validated LOBSTER data and causal time-based replay |
| `edge_strategy`, `matched`, `quote_value` | Experimental selective/empirical policies and matched-risk diagnostics |
| `evaluation`, `profiling`, `dashboard` | Paired statistical comparisons, latency/memory profiling and report generation |

The adaptive strategy uses bounded EWMA price changes, RMS volatility, previous trade imbalance, depth imbalance and negative maker markout; inventory shifts its reservation center. The cost wrapper requires an exact immediate fee-adjusted midpoint edge, except for bounded inventory-reducing orders. Neither is a future profitability guarantee. See [strategy](docs/STRATEGY.md), [cost model](docs/COST_AWARE.md), [risk](docs/RISK.md) and [integration boundary](docs/ADAPTER.md).

## Reproduce the experiments

For individual scripts set the source path first: PowerShell `$env:PYTHONPATH = "$PWD\src"`; Linux/macOS `export PYTHONPATH=src`. `run.py` sets this itself.

| Command | Output / purpose |
|---|---|
| `python -m unittest discover -s tests -v` | Unit, integration, edge and invariant tests |
| `python benchmarks/development_strategy.py` | Development-seed comparison |
| `python benchmarks/holdout.py` | 648 paired holdout/ablation/fee-stress runs |
| `python benchmarks/performance.py` | 400 vs 4,000 steps, 160 confirmation runs |
| `python benchmarks/dashboard.py` | Offline HTML terminal |
| `python benchmarks/historical_replay.py --download --rows 30000` | Optional real historical data acquisition and original replay |
| `python benchmarks/cost_aware_replay.py --rows 30000` | Historical fee-aware comparison |
| `python benchmarks/edge_replay.py` | Timed historical replay and selective candidate |
| `python benchmarks/matched_replay.py` | Equal position/order caps |
| `python benchmarks/quote_value_replay.py` | Empirical calibration and later observations |
| `python benchmarks/online_evaluation.py --historical` | Experimental online OFI adaptation and matched historical diagnostics |
| `python benchmarks/terminal_audit.py` | Realized/open PnL, paired shares and estimated liquidation |

Optional historical input: LOBSTER level-one AAPL and AMZN, 2012-06-21. Obtain unmodified sample archives from the [official sample page](https://php.lobsterdata.com/info/DataSamples.php), place them in `data/raw/`, and run without `--download` if necessary. Raw archives are not redistributed. Reported SHA-256 values record provenance, not publisher verification. See [format and execution assumptions](docs/HISTORICAL_REPLAY.md). Committed JSON reports record the candidate's measured runs. Reruns can change timing fields; do not overwrite frozen evidence without an explicit new experiment. The sample runner only regenerates HTML.

## Measured evidence

Windows 10.0.26200, CPython 3.11.9, Intel i7-1360P (12 cores/16 threads), approximately 16 GiB RAM. Synthetic values in tick-lots; historical values in hypothetical USD; never compare their absolute magnitudes.

| Synthetic primary holdout (64 runs each, zero maker bps) | Mean net PnL | Mean max drawdown | Positive runs |
|---|---:|---:|---:|
| Fixed spread | -2858.59 | 6664.27 | 33/64 |
| Inventory aware | 1003.95 | 1077.16 | 51/64 |
| Adaptive | 4549.11 | 350.47 | 60/64 |
| AEGIS Cost-Aware | 4409.23 | 342.33 | 61/64 |

Post-selection confirmation (four new seed clusters, 32 candidate runs, 1 bps maker fee): mean net +3138.54, 29/32 positive, mean max drawdown 404.01, maximum inventory 21/50, no risk halts. At 3 bps fee stress the candidate mean is -607.86. The synthetic holdout remains from the same generator family and the bootstrap intervals are descriptive. The original adaptive policy had higher primary mean PnL.

Historical results are weaker: original cost-aware candidate lost approximately $395.96 over the two original prefixes. Selective Edge reduced losses on later, matched-cap windows but did not break even. The empirical quote-value variant reported +$53.84 across three windows on 34 executed shares. Both AAPL windows had no completed buy/sell pairs; their gains were entirely directional open-inventory PnL. AMZN had six paired shares. These are limited exploratory results, not evidence of sustained spread capture or live profit.

Scale test (1 bps, seed 2027, three repetitions): 400 vs 4,000 steps took 0.0519 vs 0.7524 s; 7,715 vs 5,316 steps/s; strategy quote-call p99 16.5 vs 40.4 µs. Traced Python peak allocations 0.465 vs 4.653 MiB (not process RSS). Order submission and FIFO application led measured self-time hotspots. See [evaluation](docs/EVALUATION.md), [performance](docs/PERFORMANCE.md), [terminal audit](docs/TERMINAL_AUDIT.md), and `results/` for detailed evidence.

## Limits and next steps

- No actual tournament protocol, endpoint or exchange credentials were supplied. `QuoteSession` is a tested quote proposal boundary, not a live adapter. It relies on the caller's authoritative cancellation and fill reconciliation.
- The synthetic exchange is synchronous and its exogenous reference/flow are simplified. Original LOBSTER execution has no queue reconstruction or market impact and assumes synchronous cancellation. The separate optional L2 extension models queue-ahead and delayed cancellation, with unresolved execution ambiguity. Final marked PnL includes open inventory; the terminal audit separately estimates flattening when displayed depth suffices.
- Risk halts block new quotes and cancel simulated resting orders; adverse market movement can still increase losses on existing inventory. No brokerage margin or live multi-asset portfolio risk model is implemented; the optional spot replay enforces simulated funding and outstanding order reservations.
- Proposed 10× remediation: incremental depth updates, internal FIFO deques, streamed event traces and per-symbol single-writer sharding with serialized portfolio risk. These are proposed, not measured optimizations.

## Research and AI audit

Independent implementation, informed by Avellaneda–Stoikov (2008), Cont–Kukanov–Stoikov (2014), Guéant–Lehalle–Fernandez-Tapia, Stoikov's micro-price and HftBacktest. See [research notes](docs/QUOTE_VALUE.md), [AI precision audit](docs/AI_AUDIT_001.md), [fee audit](docs/COST_AWARE.md) and [historical accounting audit](docs/TERMINAL_AUDIT.md). AI assistance is disclosed in the submission report; verify and defend the actual implementation.

### Optional online adaptation experiment

See [online adaptive candidate and freshness watchdog](docs/ONLINE_ADAPTIVE.md). This is an experimental extension, selectable in the offline terminal. The preferred general-purpose strategy and frozen benchmark evidence remain unchanged. In 128 paired synthetic runs, Online Adaptive mean PnL was 3324.70 vs 3359.76 at 1 bps, and 813.95 vs 716.91 at 3 bps, with lower mean drawdown at both fees. In matched historical diagnostics it remained net negative in all four inspected windows. See `results/online_evaluation.json`. The timed adapter watchdog is caller-driven; no real network, order acknowledgement or live execution has been validated.

### Validation and performance margins

The generated dashboard opens on the validation scorecard: current test execution, replay reconciliation, saved-report consistency, matched strategy margins, per-regime outcomes, risk and scalability targets, and explicit failed/unverified historical and live criteria. See [validation methodology](docs/VALIDATION.md). These are diagnostic targets, not an official assignment grade.

### Optional queue-aware historical research (local only)

The optional L2 modules add anchored native-sequence validation, order-flow features, fill-conditioned calibration, conservative queue-ahead, entry/cancellation latency, funded spot portfolios and depth-based liquidation. These experiments do not replace the default synthetic candidate. No sustained historical profitability or independent holdout result is claimed. See [research closeout](docs/L2_CLOSEOUT.md) for the frozen experiment design, limitations, and local-only reproduction commands. The mandatory `python run.py` remains dependency-free; `requirements-l2.lock` pins the optional Parquet decoder. Restricted data, derived reports and generated local dashboards must remain outside Git.
