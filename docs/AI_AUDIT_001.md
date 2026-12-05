# AI assistance audit entry 001: midpoint precision

- Tool: ChatGPT (GPT-6.2).
- Original suggestion: the initial domain contract exposed `mid_ticks` using `(best_bid + best_ask) / 2` (Python binary floating point).
- Failure: a half-tick mark can be rounded away for valid large integer prices. At bid `2**53`, ask `2**53 + 1`, converting the float midpoint back to doubled ticks loses one unit of doubled ticks.
- Diagnosis: binary64 cannot represent every integer beyond `2**53`, let alone the half-tick midpoint. Using this value for accounting could corrupt exact PnL.
- Correction: retain the original float accessor for non-accounting uses; introduce `ledger.midpoint_ticks_x2`, which directly sums the bid and ask in integer arithmetic. All ledger equity and PnL methods accept doubled integer marks and use a 10,000-unit monetary scale. Future accounting callers must use the exact helper, not the float accessor.
- Verification: `test_exact_midpoint_avoids_float_rounding`, `test_half_tick_exact`, `test_large_integer_precision` and randomized reconciliation tests. The correction was exercised against the reconstructed domain module in the development environment; Windows verification uses the same tests.
- Limitation: strategy calculations may still use floating point for statistical signals; accounting must not.
