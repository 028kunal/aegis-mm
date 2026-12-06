# Durable local OMS recovery (mock only)

`aegis_mm.live.journal.DurableOMS` wraps the single-writer OMS without modifying its original state machine. Every supported action is recorded **before** in-memory dispatch and before the mock transport can send a new or cancel command. SQLite uses rollback journaling and `synchronous=FULL`; event and head updates share one transaction. Canonical JSON, consecutive sequence numbers and a SHA-256 chain detect accidental edits, missing events and truncation against the stored head. The head is not externally signed or anchored, so this is not proof against a malicious rewrite or full database rollback.

Create a session with a new file and unique session ID; recover the same file with `DurableOMS.recover(path)`. A separate SQLite owner lock prevents two cooperating processes from simultaneously using the same journal path on a local filesystem. Do not delete the `.owner` file, copy a live database or run multiple sessions on the same venue account. SQLite locking is not distributed fencing. The session ID must be unique across separate sessions. The journal records normalized events, not raw wire packets or authoritative venue snapshots.

On restart, replay reconstructs the order IDs, statuses, fills, fees, cash, reservations, market sequence, clock and risk state. A submit committed just before a process dies is conservatively reconstructed as a pending order, regardless of whether it was sent. No submit or cancel is automatically resent. A missing venue order does not release its reservation. Every recovery latches a new-risk halt, even if later report replay and mock reconciliation agree. New-risk reopening is deliberately not implemented. An unknown order or pending cancellation may require independent authoritative intervention; do not infer cancellation from a timeout. A recovered mock session does not reconstruct its prior transport deadlines. Report replay assumes ordered authoritative reports; it is not a venue-specific drop-copy implementation.

Journal append failures poison the wrapper and block subsequent actions, including cancel and report ingestion, rather than permit unjournaled changes. An external venue cancellation mechanism and independent risk monitoring would be necessary if storage fails in actual deployment. Use a local directory with adequate storage, restrict filesystem permissions, and do not commit journals or credentials. The demonstration uses a temporary directory. The synchronous writes intentionally prioritize durability, not microsecond latency. Every watchdog action is recorded; no retention/compaction or hardware power-loss guarantees are provided. A real integration needs separate durable raw feed capture, venue reconciliation, actual transport, clock epoch handling, bounded storage and operator procedures.

Run:

```powershell
$env:PYTHONPATH = "$PWD\src"
python -m unittest discover -s tests/unit -p test_live_journal.py -v
python benchmarks/mock_recovery.py
python run.py
```

Tests include a real child-process `os._exit` immediately after the write-ahead commit and before dispatch. Other restart scenarios use an in-process independent mock venue surviving the client restart. They verify exact accounting, reservations, duplicate-report idempotence, fill/cancel race, missing-order conservatism, corruption, owner contention and storage-failure fail-closed behavior. No live trading, exchange certification, distributed fault tolerance, or profitability is demonstrated.
