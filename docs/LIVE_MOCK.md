# Phase 27: deterministic mock exchange

This is a local protocol simulator, not a venue API or a market-impact model. It
uses explicit synthetic fill injections. No sockets, credentials, exchange
access, real funds or real orders are involved. It is independent of the
historical calibration pipeline and makes no profitability claim.

`MockVenue` owns a separate order map, cash, position and fee balance. It
checks post-only crossing, funded orders, self-crosses and fill bounds at
arrival. `MockLink` schedules commands with virtual latency, retains the
ordered execution report stream and advances its cursor only after application.
A command lost before acceptance and one accepted with a lost transport reply
both appear ambiguous to the client. Neither is retried. Commands already in
flight may reach the venue during a disconnect. Disconnection alone does not
cancel orders. `MockSession` connects these components to the existing OMS.

The session serializes all operations. At each virtual timestamp, previously
scheduled commands are processed before the caller's new market or fill event.
Reports arriving at a deadline take precedence over that deadline. The client
latches on ambiguous outcomes, stale data, disconnects or reconciliation
mismatches. A late report can update balances and release reservations only if
it is authoritative; it does not reopen the risk gate. A replayed exact
execution report is idempotent. `compare()` is a diagnostic: invoke after
pending commands and reports have drained, otherwise it can latch a mismatch.
Unknown absent orders remain unresolved, not automatically rejected. Kill and
cancel-all attempt to cancel available outstanding orders; they cannot promise
remote cancellation while disconnected or where a cancellation is ambiguous.

Run:

```powershell
$env:PYTHONPATH="$PWD\src"
python -m unittest discover -s tests/unit -p test_live_mock.py -v
python benchmarks/mock_session.py
python run.py
```

The scenario demonstration verifies a completed partial-fill/cancel sequence,
account reconciliation, disconnect and fill replay, and no new orders after a
latched halt. It is not a performance or network benchmark. The mock retains
state only in memory. Stream delivery is ordered (no arbitrary packet
reordering); there is no durable journal, process-restart recovery, real clock
or latency measurement, protocol authentication, external reconciliation,
exchange-specific rate limiting, or tournament policy certification. Future
phases must implement and verify these independently. Unknown tournament
rules/API remain a hard blocker to actual integration.
