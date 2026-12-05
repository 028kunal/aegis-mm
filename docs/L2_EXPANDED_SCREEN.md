# Expanded calibration screen

The nine-hour pilot nominated no candidate. This optional local experiment expands the predeclared November 1–3, 2026 calibration dates to all 72 UTC hours; the existing three cycle candidates, seven matched strategies, order size, fees, latency, and seven selection gates are unchanged. Passive Cycle remains a comparator, not a newly selected candidate. Independent capital/inventory resets every hour mean this is **not** a continuous three-day trading portfolio.

Every planned hour is accounted for. A confirmed stream/coverage error or archive HTTP 404 is explicitly excluded; other errors block. At least 18 accepted hours per day are required for nomination. No substitution or PnL-based exclusions. Failed or missing hours remain a potential selection bias; the floor is a research diagnostic, not an exchange guarantee. This is expanded in-sample evidence, including the previously examined nine hours. Development/holdout dates remain untouched. If no candidate qualifies, retain NONE and stop tuning this dataset.

`python benchmarks/l2_expanded_screen.py --max-mib 4096 --accept-personal-research-terms`

The script verifies hashes, uses pinned PyArrow, preserves local per-hour receipts bound to source/config/data and writes progress after each hour. Run only one instance. Re-running with unchanged code/config reuses completed receipts, revalidates hashes, and retries rejected hours. The cap covers downloaded archives, not Python's temporary memory or receipt disk space. No raw archives, derived reports or model parameters should be committed without permission. Output stays under `data/raw/crypto_l2/`. A local report with no nomination is a valid experiment outcome, not a software failure.
