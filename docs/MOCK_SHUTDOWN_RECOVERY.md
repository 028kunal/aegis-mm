# Mock shutdown recovery (Phase 29C)

This extends the local single-writer mock, not real exchange connectivity. Call
`recover_shutdown(session, now)` explicitly after a halt. The operation advances
virtual time, consumes available reports, and requires a connected transport,
no queued commands, a completely drained retained report stream, equal cash,
position and fees, and matching order identities and cumulative quantities.
It validates the entire snapshot before releasing any reservations or retrying
any cancellation. It never emits a new order. A refusal preserves uncertainty.

* A locally pending/unknown order with no venue ID, no fills, and no record in
  the mock's complete order history becomes terminal `ABSENT`. Its reservation
  is released, but no rejection report or fictitious venue ID is invented.
* A known working order may receive one cancellation per explicitly invoked,
  successfully fenced pass. A subsequent call cannot repeat it while commands
  or reports remain pending. A lost retry leaves reservations intact.
* A fill racing cancellation is accounted from its authoritative execution
  report; cancellation does not invent a fill or flatten the account.
* Both recovery actions are write-ahead journal operations. Replay reconstructs
  state without dispatch. Storage failure blocks transport. Reopening is not
  supported. An unexpected report after confirmed mock absence fails closed.
* Monitoring distinguishes flat inventory from a clean order shutdown and now
  requires connectivity for a clean verdict.

The mock guarantees complete retained order history and a drained deterministic
command heap under single ownership. A real venue's `order not found` is not
sufficient evidence, and a real adapter must establish authoritative request
fencing, order/history completeness, execution reconciliation and rate-limit
compliance. No real network, transport certification, persistent remote venue,
liquidation policy or distributed fencing is supplied. Journal hashes are
integrity checks, not signatures or external attestation. Direct OMS methods
trust the controller's mock proof arguments; they are not independently
verified exchange proofs. The benchmark uses synthetic reports, not economic
evidence. The older finite-stress diagnostic deliberately reproduces unresolved
faults before an explicit recovery pass; its recorded result is preserved.

Run `python -m unittest discover -s tests/unit -p test_live_recovery.py -v`
and `python benchmarks/mock_shutdown_recovery.py`, then `python run.py`.
