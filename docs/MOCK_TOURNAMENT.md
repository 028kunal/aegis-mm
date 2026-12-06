# Automatic mock tournament (Phase 29A)

Run `python benchmarks/mock_tournament.py` and `python run.py`.

The runner wires the existing AegisCostAware strategy to the independent OMS,
durable journal, and deterministic mock venue. It accepts normalized top-of-book
observations and optional previous-interval signed/total trade volume from the
caller; own-fill markout is unavailable (zero placeholder), so this is not full
signal parity with the synthetic backtest. No learned historical candidate is
promoted. The runner caps sell quantity to unreserved funded inventory, and the
independent OMS performs its normal risk checks. Replacement orders wait for
all prior orders to become terminal. Session end halts new risk and attempts
cancellation; it does not automatically flatten or guarantee remote cancellation.

The policy specifies an illustrative instrument, virtual session window, new
submission attempt count and rolling rate budget, quantity, notional and proposal
limits. These are **not Yubi's official rules**. Emergency cancellations are
exempt from this illustrative new-order budget; a real venue's cancellation and
request limits must be implemented separately. The runner is the sole intended
strategy entry point; direct access to the mock session bypasses these tournament
checks but not OMS risk. No wall-clock scheduler, network transport, authentication,
market matching, automatic reopening, or persistent tournament-policy state is
provided. The durable OMS remains halted after restart. The caller must drive
heartbeats, observe unresolved cancellations and reconcile before any further
activity. The demonstration injects synthetic fills and is not profitability proof.

Tests cover automatic strategy output, cancel confirmation, funded inventory,
rate and total limits, quantity/notional, separate OMS limits, session window,
wrong instrument, stale/gapped feed, strategy errors, disconnection and invalid
policy. The demo exercises the journal and independently reconciles mock venue
orders, cash, inventory, fees, report stream and pending commands.
