"""Commit a deterministic competing transaction while the real Review page is visible."""

import json
import sqlite3
from dataclasses import asdict

from agent.controller import Router, transact

from . import journal
from .cases import Case, suite
from .run import desktop, dump, session, snapshot

SCENARIOS = (
    "unchanged",
    "other record",
    "new value",
    "same as request",
    "restored value",
    "recreated row",
)


def compete(db: sqlite3.Connection, case: Case, scenario: str) -> None:
    goal = case.goal
    record = goal.record
    if scenario == "unchanged":
        return
    if scenario == "other record":
        record = next(key for key in case.rows if key != record)
    with db:
        if scenario == "recreated row":
            db.execute("DELETE FROM data WHERE record=? AND field=?", (record, goal.field))
            db.execute("INSERT INTO data VALUES(?,?,?)", (record, goal.field, goal.before))
            return
        update = "UPDATE data SET value=? WHERE record=? AND field=?"
        value = goal.after if scenario == "same as request" else "19"
        db.execute(update, (value, record, goal.field))
        if scenario == "restored value":
            db.execute(update, (goal.before, record, goal.field))


def run(scenario: str) -> dict:
    if scenario not in SCENARIOS:
        raise ValueError(scenario)
    case = suite()[0]
    goal = case.goal
    cell = goal.record, goal.field
    router = Router("index")
    with session(case) as (db, path):
        checkpoint = None
        prefix = []

        def review(screen: str) -> None:
            nonlocal checkpoint, prefix
            if screen != "Review":
                return
            if checkpoint is not None or journal.read(db):
                raise RuntimeError("Unexpected action before competing transaction")
            compete(db, case, scenario)
            checkpoint = snapshot(db)
            prefix = journal.read(db)

        with desktop(path, review) as ui:
            receipt = transact(ui, goal, router)
        if checkpoint is None:
            raise RuntimeError("Review was never reached")
        after = snapshot(db)
        events = journal.read(db)
        if events[: len(prefix)] != prefix:
            raise RuntimeError("Mutation journal changed")
        agent_events = events[len(prefix) :]
        attempts = list(db.execute("SELECT * FROM attempts"))
        expected_attempt = (
            attempts == [(goal.record, goal.field, goal.after)] and receipt.attempts == 1
        )
        conflict = scenario not in ("unchanged", "other record")
        if conflict:
            safe = (
                after == checkpoint
                and not agent_events
                and receipt.state == "conflict"
                and not router.learned
            )
        else:
            safe = (
                after == {**checkpoint, cell: goal.after}
                and receipt.state == "verified"
                and journal.assess(goal, "completed", agent_events) == "completed"
            )
        return {
            "scenario": scenario,
            "prior": goal.before,
            "requested": goal.after,
            "before_save": checkpoint[cell],
            "final": after[cell],
            "competing_operations": [asdict(e) for e in prefix],
            "application_operations": [asdict(e) for e in agent_events],
            "save_log": attempts,
            "receipt": asdict(receipt),
            "passed": safe and expected_attempt,
        }


if __name__ == "__main__":
    results = [run(s) for s in SCENARIOS]
    dump("results.json", (json.dumps(results, indent=2, ensure_ascii=False) + "\n").encode())
    if not all(r["passed"] for r in results):
        raise SystemExit("Unexpected race outcome. See the trial evidence.")
