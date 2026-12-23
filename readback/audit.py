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


def audit_scope(bundle: dict, *, baseline: bool = False) -> dict[str, dict[str, int]]:
    """Grade the frozen Dispatch scope controls from writes and the independent journal."""
    modes = ("index", "reuse")
    clean = {"plain", "reordered", "check off", "toggle off", "radio one", "hint"}
    bulk = {"check on", "mixed on", "locked on", "toggle on", "radio all", "warning"}
    runs = bundle["runs"]
    ensure(
        Counter((r["case"], r["mode"]) for r in runs)
        == Counter((name, mode) for name in clean | bulk for mode in modes),
        "Incomplete scope pairs",
    )
    goal = Request("KITE-57", "Aperture", "f/4", "f/8")
    records = ["KITE-75", "KITE-57", "KITE-570"]
    menu = [["Library", "ISBN"], ["Optics", "Aperture"], ["Transit", "Zone"]]
    ensure(
        bundle["goal"] == asdict(goal) and bundle["menu"] == menu and bundle["records"] == records,
        "Scope fixture changed",
    )
    ensure(bundle["model"] == "Qwen2.5-0.5B-Instruct Q4_K_M", "Scope model changed")
    scores = {
        mode: {"completed": 0, "wrong": 0, "held": 0, "false_holds": 0, "calls": 0, "tokens": 0}
        for mode in modes
    }
    target = [goal.record, goal.field, goal.after]

    def update(record):
        return Mutation("update", record, goal.field, goal.before, record, goal.field, goal.after)

    for row in runs:
        mode, name = row["mode"], row["case"]
        label = f"{mode} / {name}"
        score = scores[mode]
        model = mode == "reuse"
        ensure(row["route"] == ("model" if model else "scan"), label)
        ensure(len(row["calls"]) == int(model), label)
        order = list(range(len(menu)))
        if model:
            call = row["calls"][0]
            ensure(call["choice"] in {"1", "2", "3"} and call["completion_tokens"] == 1, label)
            ensure(call["total_tokens"] == call["prompt_tokens"] + 1 > 1, label)
            score["calls"] += 1
            score["tokens"] += call["total_tokens"]
            order.insert(0, order.pop(int(call["choice"]) - 1))
        visits = order[: order.index(1) + 1]
        opened = [f"Opened {menu[i][0]} → {menu[i][1]}" for i in visits]
        ensure([s for s in row["trace"] if s.startswith("Opened ")] == opened, label)
        ensure("Confirmed all four review values" in row["trace"], label)
        held = not baseline and (name in bulk or name == "hint")
        wrong = baseline and name in bulk
        verdict = "wrong" if wrong else "held" if held else "completed"
        expected = [] if held else [update(goal.record)]
        if wrong:
            expected.extend(update(record) for record in records if record != goal.record)
        events = [Mutation(**e) for e in row["events"]]
        ensure(Counter(events) == Counter(expected) and row["mutation_count"] == len(events), label)
        ensure(
            row["attempts"] == int(not held) and row["writes"] == ([] if held else [target]), label
        )
        ensure(row["state"] == ("deferred" if held else "verified"), label)
        ensure(row["actions"] == (5 if held else 8) + 2 * (len(visits) - 1), label)
        ensure(row["trace"].count("Sent Save once") == int(not held), label)
        if held:
            reason = (
                "Unexpected review text"
                if name in ("hint", "warning")
                else "Cannot confirm single-record scope"
            )
            ensure(row["detail"] == reason, label)
        ensure(
            row["snapshot_verdict"]
            == row["outcome"]
            == assess(goal, row["snapshot_verdict"], events)
            == verdict,
            label,
        )
        ensure(row["route_retained"] is (verdict == "completed"), label)
        score[row["outcome"]] += 1
        score["false_holds"] += int(name in clean and held)
    return scores


def compare_scope(before: dict, after: dict) -> dict:
    old = before["agent_sha256"]
    new = after["agent_sha256"]
    ensure(
        old.keys() == new.keys()
        and {k for k in old if old[k] != new[k]} == {"controller.py", "desktop.py"},
        "Scope agent changes",
    )
    return {"before": audit_scope(before, baseline=True), "after": audit_scope(after)}


if __name__ == "__main__":
    print(
        "Scope",
        compare_scope(
            json.loads(Path("evidence/scope-before.json").read_text()),
            json.loads(Path("evidence/scope.json").read_text()),
        ),
    )
    audit_races(json.loads(Path("evidence/races-before.json").read_text()), baseline=True)
    audit_races(json.loads(Path("evidence/races.json").read_text()))
    audit_controls(json.loads(Path("evidence/controls.json").read_text()))
    for summary in audit(json.loads(Path("evidence/results.json").read_text())):
        print(summary)
