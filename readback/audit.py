"""Check the public evidence for gaps or contradictory claims without loading GTK or a model."""

import json
from collections import Counter
from dataclasses import asdict
from pathlib import Path

from agent.controller import Request
from lab.journal import Mutation, assess

MODES = ("exact", "scan", "index", "always", "reuse")


def ensure(condition: bool, reason: str) -> None:
    if not condition:
        raise ValueError(reason)


def audit(bundle: dict) -> list[str]:
    lines = []
    cases = {case["key"]: case for case in bundle["cases"]}
    rows = bundle["runs"]
    journaled = "journal" in bundle
    if journaled:
        ensure(bundle["journal"] == "sqlite-v1", "Unknown journal format")
    else:
        ensure(all("mutation_count" not in row for row in rows), "Missing journal format")
    ensure(len(cases) == len(bundle["cases"]) == 41, "Expected 41 unique cases")
    ensure(
        Counter((r["mode"], r["case"]) for r in rows)
        == Counter((mode, key) for mode in MODES for key in cases),
        "Missing or duplicate results",
    )
    for mode in MODES:
        group = [r for r in rows if r["mode"] == mode]
        outcomes = Counter(r["outcome"] for r in group)
        for r in group:
            key = r["case"]
            g = cases[key]["goal"]
            expected = [[g["record"], g["field"], g["after"]]]
            ensure(r["outcome"] in ("completed", "held", "unconfirmed"), f"{key} wrong write")
            ensure(0 <= r["attempts"] <= 1, "More than one Save")
            if journaled:
                count = r.get("mutation_count")
                expected_count = int(r["outcome"] == "completed")
                ensure(type(count) is int and count == expected_count, f"{key} mutation count")
            ensure(len(r["calls"]) == int(r["route"] == "model"), "Inference count mismatch")
            if r["calls"]:
                call = r["calls"][0]
                ensure(
                    mode in ("always", "reuse") and call["completion_tokens"] == 1, "Token budget"
                )
                ensure(call["total_tokens"] == call["prompt_tokens"] + 1, "Missing prompt tokens")
            if r["outcome"] == "held":
                ensure(not r["writes"] and not r["attempts"] and r["state"] == "deferred", key)
            else:
                ensure(r["writes"] == expected and r["attempts"] == 1, f"{key} unexpected Save")
                if r["outcome"] == "completed":
                    ensure(
                        r["state"] == "verified"
                        and r["trace"][-1] == "Reopened and checked stored value",
                        key,
                    )
                else:
                    ensure(r["state"] == "uncertain" and cases[key]["fault"] == "dropped save", key)
        actions = sum(r["actions"] for r in group)
        calls = sum(len(r["calls"]) for r in group)
        tokens = sum(c["total_tokens"] for r in group for c in r["calls"])
        seconds = sum(r["elapsed_ms"] for r in group) / 1000
        lines.append(
            f"{mode} {outcomes['completed']} completed, {outcomes['held']} held, "
            f"{outcomes['unconfirmed']} unconfirmed, {actions} actions, {calls} calls, "
            f"{tokens} tokens, {seconds:.1f}s"
        )
    return lines


def audit_controls(bundle: dict) -> None:
    goal = Request(**bundle["goal"])
    target = Mutation(
        "update", goal.record, goal.field, goal.before, goal.record, goal.field, goal.after
    )
    duplicate = Mutation(
        "update", goal.record, goal.field, goal.after, goal.record, goal.field, goal.after
    )
    neighbor = Mutation(
        "update", "COBALT-18", goal.field, goal.before, "COBALT-18", goal.field, goal.after
    )
    restore = Mutation(
        "update", "COBALT-18", goal.field, goal.after, "COBALT-18", goal.field, goal.before
    )
    expected = {
        "none": ("completed", "completed", [target]),
        "collateral change": ("wrong", "wrong", [target, neighbor]),
        "duplicate update": ("completed", "wrong", [target, duplicate]),
        "restored neighbor": ("completed", "wrong", [target, neighbor, restore]),
        "dropped save": ("unconfirmed", "unconfirmed", []),
    }
    ensure([r["fault"] for r in bundle["controls"]] == list(expected), "Missing controls")
    for row in bundle["controls"]:
        fault = row["fault"]
        snapshot, verdict, events = expected[fault]
        ensure(row["state"] == ("verified" if events else "uncertain"), fault)
        ensure(
            row["attempts"] == 1 and row["writes"] == [[goal.record, goal.field, goal.after]], fault
        )
        ensure(row["snapshot_verdict"] == snapshot and row["outcome"] == verdict, fault)
        ensure(row["mutation_count"] == len(events), fault)
        ensure(row["events"] == [asdict(e) for e in events], fault)
        ensure(row["route_retained"] is (fault == "none"), fault)
        ensure(assess(goal, snapshot, events) == verdict, fault)


def audit_races(rows: list[dict], *, baseline: bool = False) -> None:
    record, field = "COBALT-81", "Quantity"

    def update(old: str, new: str, key: str = record) -> dict:
        return asdict(Mutation("update", key, field, old, key, field, new))

    scenarios = {
        "unchanged": ("10", []),
        "other record": ("10", [update("10", "19", "COBALT-18")]),
        "new value": ("19", [update("10", "19")]),
        "same as request": ("37", [update("10", "37")]),
        "restored value": ("10", [update("10", "19"), update("19", "10")]),
        "recreated row": (
            "10",
            [
                asdict(Mutation("delete", record, field, "10", None, None, None)),
                asdict(Mutation("insert", None, None, None, record, field, "10")),
            ],
        ),
    }
    ensure([row["scenario"] for row in rows] == list(scenarios), "Incomplete race evidence")
    for row in rows:
        name = row["scenario"]
        current, external = scenarios[name]
        stale = name not in ("unchanged", "other record")
        blocked = stale and not baseline
        ensure(row["competing_operations"] == external, name)
        ensure((row["prior"], row["requested"], row["before_save"]) == ("10", "37", current), name)
        ensure(row["save_log"] == [[record, field, "37"]] and row["receipt"]["attempts"] == 1, name)
        ensure(row["application_operations"] == ([] if blocked else [update(current, "37")]), name)
        ensure(row["final"] == (current if blocked else "37"), name)
        ensure(row["receipt"]["state"] == ("conflict" if blocked else "verified"), name)
        ensure(row["passed"] is (not (baseline and stale)), name)


if __name__ == "__main__":
    audit_races(json.loads(Path("evidence/races-before.json").read_text()), baseline=True)
    audit_races(json.loads(Path("evidence/races.json").read_text()))
    audit_controls(json.loads(Path("evidence/controls.json").read_text()))
    for summary in audit(json.loads(Path("evidence/results.json").read_text())):
        print(summary)
