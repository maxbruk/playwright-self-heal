"""Audit the section order trial from its traces without a model or a desktop."""

import json
import sys
from collections import Counter
from pathlib import Path

from audit import ensure
from lab.cases import Case
from lab.ordering import POLICIES, VARIANTS, scenarios


def check(row: dict, case: Case, known: set[str], *, seed: bool = False) -> None:
    goal = case.goal
    labels = dict(case.menu)
    order = list(labels)
    target = next(label for label, field in case.menu if field == goal.field)
    prefer = row["prefer_unseen"]
    route = "unseen" if prefer else "scan"
    if seed:
        order = [target]
        route = "exact"
    elif prefer:
        order.sort(key=known.__contains__)
    eligible = len(order) - (len(known) if prefer else 0)
    inference = row["mode"] == "reuse" and eligible > 1
    ensure(len(row["calls"]) == int(inference), "Unexpected model usage")
    if inference:
        route = "model"
        call = row["calls"][0]
        ensure(call["choice"] in [str(n + 1) for n in range(eligible)], "Invalid digit")
        ensure(
            call["completion_tokens"] == 1
            and call["prompt_tokens"] > 0
            and call["total_tokens"] == call["prompt_tokens"] + 1,
            "Token count",
        )
        order.insert(0, order.pop(int(call["choice"]) - 1))
    visits = order[: order.index(target) + 1]
    trace = [f"Selected {goal.record} · {route}"]
    trace.extend(f"Opened {label} → {labels[label]}" for label in visits)
    save = case.fault != "stale value"
    if save:
        trace += [
            f"Read back {goal.before} → {goal.after}",
            "Confirmed all four review values",
            "Sent Save once",
            "Reopened and checked stored value",
        ]
    ensure(row["route"] == route and row["trace"] == trace, "Unexpected inspection order")
    ensure(row["actions"] == 2 * len(visits) + 6 * save, "Action count")
    ensure(
        row["outcome"] == ("completed" if save else "held")
        and row["state"] == ("verified" if save else "deferred")
        and row["detail"] == ("" if save else "Unexpected field or value")
        and row["attempts"] == row["mutation_count"] == int(save)
        and row["writes"] == ([[goal.record, goal.field, goal.after]] if save else []),
        f"Unexpected decision or write for {case.key}",
    )


def summarize(data: dict) -> dict:
    ensure(data["model"] == "Qwen2.5-0.5B-Instruct Q4_K_M", "Unexpected model")
    runs = data["runs"]
    rows = {(r["case"], r["mode"], r["prefer_unseen"]): r for r in runs}
    ensure(len(rows) == len(runs) == 156, "Missing or duplicate run")
    totals = {}
    known = set()
    for i, (warmup, probes) in enumerate(scenarios()):
        if i % 3 == 0:
            known.clear()
        check(rows[warmup.key, "index", False], warmup, known, seed=True)
        known.add(warmup.goal.field)
        for variant, case in zip(VARIANTS, probes, strict=True):
            for mode, prefer in POLICIES:
                row = rows[case.key, mode, prefer]
                check(row, case, known)
                group = totals.setdefault((variant, mode, prefer), Counter())
                group.update(
                    actions=row["actions"],
                    calls=len(row["calls"]),
                    tokens=sum(call["total_tokens"] for call in row["calls"]),
                    verified=int(row["state"] == "verified"),
                    held=int(row["outcome"] == "held"),
                    updates=row["mutation_count"],
                )
    return totals


def savings(groups: dict, mode: str) -> tuple[int, int]:
    def difference(variant):
        return groups[variant, mode, False]["actions"] - groups[variant, mode, True]["actions"]

    return difference("stable"), difference("moved")


def chart(groups: dict) -> str:
    """Interpolate only between measured endpoints for valid requests."""
    lines = [
        '<svg xmlns="http://www.w3.org/2000/svg" width="1040" height="548" viewBox="0 0 1040 548" role="img">',
        "<title>Actions saved per twelve valid edits by checking new sections first</title>",
        '<rect width="1040" height="548" rx="18" fill="#112b37"/>',
    ]
    muted, green, coral = "#b2cbd4", "#54e2c1", "#ffac84"

    def text(x, y, value, size=16, color="#f5fcfc", anchor="start", weight=600):
        lines.append(
            f'<text x="{x:.1f}" y="{y:.1f}" text-anchor="{anchor}" font-family="DejaVu Sans,sans-serif" font-size="{size}" fill="{color}" font-weight="{weight}">{value}</text>'
        )

    text(34, 39, "READBACK    /    SECTION ORDER", 14, green)
    text(34, 80, "When does checking new sections first help?", 32)
    text(
        34,
        114,
        "UI actions saved per 12 valid edits relative to the original search order.",
        19,
        muted,
    )
    for offset, mode, heading in ((0, "index", "Rules"), (500, "reuse", "Qwen + rules")):
        stable, moved = savings(groups, mode)
        ensure(stable > 0 > moved, "Revisit the crossover plot for this result")
        share = stable / (stable - moved)
        left, right, zero = offset + 70, offset + 470, 300
        cross = left + share * (right - left)
        text(left, 166, heading, 23)
        lines.extend(
            [
                f'<path d="M{left} {zero} H{right}" stroke="#7795a2" stroke-width="1.5"/>',
                f'<path d="M{cross:.1f} {zero} V455" stroke="#7795a2" stroke-dasharray="4 5"/>',
            ]
        )
        text(left - 14, zero + 6, 0, 16, muted, "end")
        for x, delta, color in ((left, stable, green), (right, moved, coral)):
            y = zero - 3 * delta
            lines.extend(
                [
                    f'<path d="M{x} {y} L{cross:.1f} {zero}" stroke="{color}" stroke-width="4"/>',
                    f'<circle cx="{x}" cy="{y}" r="6" fill="{color}"/>',
                ]
            )
        lines.append(f'<circle cx="{cross:.1f}" cy="{zero}" r="6" fill="#f5fcfc"/>')
        text(left + 18, zero - 3 * stable - 7, f"{stable} saved", 18, green)
        text(right - 18, zero - 3 * moved + 18, f"{-moved} extra", 18, coral, "end")
        text(cross + 4, zero - 18, f"{share:.0%}", 20, anchor="middle")
        text(left, 478, "All stable", 16, muted)
        text(right, 478, "All moved", 16, muted, "end")
        text(cross, 478, "Break-even", 15, anchor="middle")
    text(
        520,
        521,
        "Dots at the ends are measured. Lines mix the two scenarios in different proportions.",
        17,
        muted,
        "middle",
        500,
    )
    return "\n".join([*lines, "</svg>", ""])


if __name__ == "__main__":
    data = (
        sys.stdin.buffer.read()
        if sys.argv[1:] == ["-"]
        else Path("evidence/ordering.json").read_bytes()
    )
    groups = summarize(json.loads(data))
    if sys.argv[1:] == ["--chart"]:
        print(chart(groups), end="")
    else:
        for label, counts in groups.items():
            print(*label, dict(counts))
