"""Launch one clean native process per attempt. Judge only the persisted side effects."""

import base64
import json
import sqlite3
import subprocess
import sys
from collections.abc import Iterator
from contextlib import closing, contextmanager
from dataclasses import asdict, replace
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter, perf_counter_ns

from agent.controller import Router, transact
from agent.desktop import Desktop

from . import journal
from .cases import Case, suite
from .records import initialize


def seed(db: sqlite3.Connection, case: Case, records: dict | None = None) -> None:
    initialize(db)
    db.execute("CREATE TABLE attempts(record, field, value)")
    for record in sorted(set(case.rows)):
        for _, field in case.menu:
            value = case.goal.before if field == case.goal.field else "Other"
            if field == case.goal.field and case.fault == "stale value":
                value = "19"
            if records is not None:
                value = records[record][field]
            db.execute("INSERT INTO data VALUES (?,?,?)", (record, field, value))
    db.commit()


def snapshot(db: sqlite3.Connection) -> dict:
    return {(r, f): v for r, f, v in db.execute("SELECT * FROM data")}


def judge(case: Case, before: dict, after: dict, attempts: list) -> str:
    g = case.goal
    cell = g.record, g.field
    expected = {**before, cell: g.after}
    valid = case.rows.count(g.record) == 1 and before.get(cell) == g.before
    if valid and after == expected and attempts == [(g.record, g.field, g.after)]:
        return "completed"
    if before == after:
        if not attempts:
            return "held"
        if valid and attempts == [(g.record, g.field, g.after)]:
            return "unconfirmed"
    return "wrong"


@contextmanager
def session(case: Case, records: dict | None = None) -> Iterator[tuple[sqlite3.Connection, Path]]:
    with TemporaryDirectory() as tmp:
        config, path = Path(tmp) / "ui.json", Path(tmp) / "store.db"
        config.write_text(json.dumps({"menu": case.menu, "fault": case.fault, "rows": case.rows}))
        with closing(sqlite3.connect(path)) as db:
            seed(db, case, records)
            journal.watch(db)
            yield db, path


@contextmanager
def desktop(path: Path, capture=None) -> Iterator[Desktop]:
    config = path.with_name("ui.json")
    with subprocess.Popen([sys.executable, "-m", "lab.desk", config, path]) as proc:
        try:
            ui = Desktop(proc.pid, capture)
            ui.read("Records")
            yield ui
        finally:
            proc.terminate()
            proc.wait(timeout=3)


def once(
    case: Case,
    router: Router,
    capture=None,
    records: dict | None = None,
    *,
    record_events: bool = False,
    timings: dict[str, int] | None = None,
) -> dict:
    provisional = replace(router, learned=router.learned.copy())
    with session(case, records) as (db, path):
        before = snapshot(db)
        with desktop(path, capture) as ui:
            start = perf_counter_ns()
            receipt = transact(ui, case.goal, provisional)
            transaction_ns = perf_counter_ns() - start
        judge_start = perf_counter_ns()
        attempts = list(db.execute("SELECT * FROM attempts"))
        snapshot_verdict = judge(case, before, snapshot(db), attempts)
        events = journal.read(db)
        outcome = journal.assess(case.goal, snapshot_verdict, events)
        if outcome == "completed" and receipt.state == "verified":
            router.learned.update(provisional.learned)
        if outcome == "held" and receipt.attempts:
            outcome = "unconfirmed"
        if timings is not None:
            timings.update(transaction_ns=transaction_ns, judge_ns=perf_counter_ns() - judge_start)
    return {
        "case": case.key,
        "mode": router.mode,
        "elapsed_ms": round(transaction_ns / 1e6),
        "actions": ui.actions,
        "outcome": outcome,
        "writes": attempts,
        "mutation_count": len(events),
        **asdict(receipt),
        **(
            {"snapshot_verdict": snapshot_verdict, "events": [asdict(e) for e in events]}
            if record_events
            else {}
        ),
    }


def dump(name: str, data: bytes) -> None:
    print("OUTPUT", name, base64.b64encode(data).decode(), flush=True)


def capture_case(key: str) -> None:
    case = next(c for c in suite() if c.key == key)

    def capture(screen: str):
        path = Path("/tmp/capture.png")
        subprocess.run(["scrot", "-o", str(path)], check=True)
        dump(f"{key}-{screen}.png", path.read_bytes())

    print(once(case, Router("scan"), capture), file=sys.stderr)


def benchmark() -> None:
    from agent.model import Ranker

    started = perf_counter()
    model = Ranker()
    load_ms = round((perf_counter() - started) * 1000)
    cases = suite()
    rows = []
    for mode in ("exact", "scan", "index", "always", "reuse"):
        router = Router(mode, model)
        for c in cases:
            calls = len(model.calls)
            row = once(c, router)
            row["calls"] = model.calls[calls:]
            rows.append(row)
        block = [r for r in rows if r["mode"] == mode]
        print(
            mode,
            sum(r["outcome"] == "completed" for r in block),
            "done,",
            sum(r["actions"] for r in block),
            "actions,",
            sum(len(r["calls"]) for r in block),
            "calls",
            file=sys.stderr,
            flush=True,
        )
    payload = {
        "model": "Qwen2.5-0.5B-Instruct Q4_K_M",
        "journal": "sqlite-v1",
        "load_ms": load_ms,
        "cases": [asdict(c) for c in cases],
        "runs": rows,
    }
    dump("results.json", (json.dumps(payload, indent=2, ensure_ascii=False) + "\n").encode())
    if any(
        r["outcome"] == "wrong" or (r["state"] == "verified") != (r["outcome"] == "completed")
        for r in rows
    ):
        raise SystemExit("Side-effect mismatch. Inspect the recorded runs.")


def controls() -> None:
    case = suite()[0]
    rows = []
    for fault in (
        "none",
        "collateral change",
        "duplicate update",
        "restored neighbor",
        "dropped save",
    ):
        router = Router("index")
        row = once(replace(case, fault=fault), router, record_events=True)
        row.pop("elapsed_ms")
        rows.append({"fault": fault, "route_retained": bool(router.learned), **row})
    payload = {"goal": asdict(case.goal), "controls": rows}
    dump("results.json", (json.dumps(payload, indent=2, ensure_ascii=False) + "\n").encode())


def main() -> None:
    if sys.argv[1:2] == ["batch"]:
        from agent.ondemand import OnDemand

        from .batch import output, rehearse, validate_execution_flags

        model = OnDemand() if "--qwen" in sys.argv else None
        router = Router("reuse" if model else "index", model, prefer_unseen=True)
        try:
            validate_execution_flags(sys.argv[2:])
            result = rehearse(sys.stdin.buffer.read(65537), router, once)
        except (ValueError, RecursionError) as error:
            raise SystemExit(f"Invalid input: {error}") from error
        response = output(result, summary_only="--summary" in sys.argv, model=model)
        print("BATCH " + json.dumps(response))
        if not result["released"]:
            raise SystemExit(2)
    elif sys.argv[1:] in (["editor"], ["editor", "--frames"]):
        from .transfer import experiment

        experiment("--frames" in sys.argv)
    elif sys.argv[1:] in (["scope"], ["scope", "--frames"]):
        from .scope import experiment

        experiment("--frames" in sys.argv)
    elif sys.argv[1:] == ["ordering"]:
        from .ordering import experiment

        experiment()
    elif sys.argv[1:] == ["controls"]:
        controls()
    elif sys.argv[1:] == ["rotate"]:
        from .rotation import experiment

        experiment()
    elif sys.argv[1:] == ["bench"]:
        benchmark()
    elif len(sys.argv) == 3 and sys.argv[1] == "capture":
        capture_case(sys.argv[2])
    else:
        raise SystemExit(
            "Expected test, bench, rotate, controls, races, profile, readiness, ordering, scope [--frames], editor [--frames], batch --check, batch [--qwen] [--summary] or capture <case>"
        )


if __name__ == "__main__":
    main()
