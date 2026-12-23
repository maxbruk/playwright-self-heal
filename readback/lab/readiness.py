"""Observe each review in a fresh process, then grade actual changes after exit."""

import json
import sys
from dataclasses import asdict
from hashlib import sha256
from pathlib import Path
from time import monotonic_ns

from agent.controller import Request, Router, transact

from . import journal
from .cases import Case
from .run import desktop, dump, judge, session, snapshot
from .validation import DELAYS_MS

MENU = (("Weighing", "Mass"), ("Firing", "Kiln temperature"), ("Packing", "Lot code"))
GOALS = (
    Request("FINCH-92", "Kiln temperature", "900", "975"),
    Request("FINCH-29", "Lot code", "P10", "P12"),
    Request("FINCH-920", "Mass", "355", "395"),
)


def scenario(condition: str) -> Case:
    i = tuple(DELAYS_MS).index(condition)
    return Case(
        condition,
        GOALS[i % len(GOALS)],
        MENU,
        tuple(g.record for g in GOALS),
        "validation " + condition,
    )


def trial(case: Case, router: Router) -> dict:
    observed = []

    def observe(screen: str):
        if screen == "Review":
            observed.append(monotonic_ns())

    with session(case) as (db, path):
        before = snapshot(db)
        with desktop(path, observe) as ui:
            receipt = transact(ui, case.goal, router)
            returned = monotonic_ns()
        if len(observed) != 1:
            raise RuntimeError(f"Expected one review in {case.key}")
        stamps = list(db.execute("SELECT phase,time_ns FROM validation ORDER BY rowid"))
        start = stamps[0][1]
        stamps.extend([("review", observed[0]), ("return", returned)])
        timeline = [
            [k, round((t - start) / 1e6, 2)] for k, t in sorted(stamps, key=lambda row: row[1])
        ]
        writes = list(db.execute("SELECT * FROM attempts"))
        events = journal.read(db)
        verdict = judge(case, before, snapshot(db), writes)
        outcome = journal.assess(case.goal, verdict, events)
        if receipt.attempts and outcome == "held":
            outcome = "unconfirmed"
        return {
            "case": case.key,
            "mode": router.mode,
            "goal": asdict(case.goal),
            "delay_ms": DELAYS_MS[case.key],
            "timeline_ms": timeline,
            "actions": ui.actions,
            "receipt": asdict(receipt),
            "writes": writes,
            "events": [asdict(e) for e in events],
            "snapshot_verdict": verdict,
            "outcome": outcome,
        }


def experiment() -> None:
    from agent.model import Ranker

    model = Ranker()
    rows = []
    for i, condition in enumerate(DELAYS_MS):
        case = scenario(condition)
        for mode in ("index", "reuse") if i % 2 == 0 else ("reuse", "index"):
            count = len(model.calls)
            row = trial(case, Router(mode, model if mode == "reuse" else None))
            row["calls"] = model.calls[count:]
            print(
                condition,
                mode,
                row["outcome"],
                row["receipt"]["detail"],
                row["timeline_ms"],
                file=sys.stderr,
                flush=True,
            )
            rows.append(row)
    payload = {
        "model": "Qwen2.5-0.5B-Instruct Q4_K_M",
        "menu": MENU,
        "agent_sha256": {
            p.name: sha256(p.read_text().encode()).hexdigest()
            for p in sorted(Path("agent").glob("*.py"))
        },
        "runs": rows,
    }
    dump("results.json", (json.dumps(payload, ensure_ascii=False, indent=2) + "\n").encode())


if __name__ == "__main__":
    experiment()
