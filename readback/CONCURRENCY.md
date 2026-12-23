# The quantity was right. Who changed it?

Dispatch shows 10 units of `COBALT-81`. The agent prepares a change to 37. While the review screen is open, a second connection commits a change to 19. The previous app overwrote 19 with 37. Reopening the record looked like success.

I ran the same six schedules before and after adding **optimistic concurrency control** to the GTK app. The new code rejected all four stale edits and allowed both valid edits. Each run used a fresh database, one Save request and zero model calls.

| What happened during review | Value just before Save | Previous app | With revision check |
| --- | ---: | --- | --- |
| No competing edit | 10 | Saved 37 | Saved 37 |
| Another record changed | 10 | Saved 37 | Saved 37 and kept the other edit |
| Target changed to 19 | 19 | Overwrote 19 | Conflict · kept 19 |
| Another writer already set 37 | 37 | Wrote 37 again | Conflict · kept 37 |
| Target changed to 19 and back to 10 | 10 | Overwrote 10 | Conflict · kept 10 |
| Row was deleted and recreated at 10 | 10 | Overwrote the new row | Conflict · kept 10 |

[Before traces](evidence/races-before.json) · [After traces](evidence/races.json) · [Application code](lab/records.py) · [Tests](tests/test_races.py)

## Why checking the value alone fails

The fourth row is an attribution problem. When another writer already set 37, the agent should claim no credit. The final two rows are identity problems. An edit that sees 10 again cannot tell whether that value is still the one that was reviewed.

```mermaid
sequenceDiagram
    participant A as Readback
    participant D as Dispatch
    participant S as SQLite
    participant B as Second writer
    D->>S: Read quantity and revision
    S-->>D: 10 at revision 1
    D-->>A: Review 10 to 37
    B->>S: Commit 19
    Note over S: Revision advances to 2
    A->>D: Save once
    D->>S: Update only if value is 10 and revision is 1
    S-->>D: Zero rows updated
    D-->>A: Conflict
    Note over A: Stop without retrying or learning this route
```

SQLite tracks a revision per record and field. An insert or update advances that revision in the same transaction as the write. The counter survives deletion, so recreating a key invalidates older drafts. Rollback discards the counter change too. The application reads the value and revision together at edit time. A single conditional `UPDATE` checks both and either writes once or affects zero rows.

The agent has no database connection. It sees the application's conflict notice on the Records page and stops. The [judge](lab/races.py) records the competing writer's journal entries separately and checks the remaining operations after the GTK process exits. Every conflict must leave the entire competing snapshot intact, with zero application updates. A correct final number by itself earns no credit.

## Repeat the experiment

Use PowerShell 7.4+ and the [restricted WSL2 guest settings](README.md#run-a-batch). From this directory, with `$guest` already defined, run the current implementation and compare its event sequences with the published expectations.

```powershell
docker --context desktop-linux build --target rules -t readback-rules:local .
docker @guest readback-rules:local races > races-rerun.json
if ($LASTEXITCODE) { throw "Unexpected race outcome. Inspect races-rerun.json." }
Get-Content -Raw races-rerun.json | docker @guest -i --entrypoint python readback-rules:local -c 'import sys,json,audit; audit.audit_races(json.load(sys.stdin))'
```

The [earlier app and controller](https://github.com/maxbruk/playwright-self-heal/tree/706c3b6489ed5a6067f2775a5238346da692f1d4/readback) were measured with the new test harness before implementing the conditional write. The harness commits the competing transaction after observing a stable Review screen and before dispatching Save. It fixes the order of operations without timing delays or probabilistic races. CI checks the recorded evidence for both versions. The VM tests repeat the guarded version.

This study covers one instrumented application with intact SQLite triggers. The same guarantee requires support from the destination application. It does not extend to Mousepad or arbitrary desktop tools. The twelve executions are a separate comparison and do not change the 205 original benchmark results.
