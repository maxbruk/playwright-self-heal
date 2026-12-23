"""Check paired review timelines and plot when the default policy acted or declined."""

import argparse
import json
import math
import sys
from collections import Counter
from dataclasses import asdict
from html import escape
from pathlib import Path

from agent.controller import Request
from audit import ensure
from lab.journal import Mutation, assess
from lab.validation import DELAYS_MS

MODES = ("index", "reuse")
LABELS = {
    "immediate": "Ready at once",
    "short": "175 ms check",
    "medium": "325 ms check",
    "long": "530 ms check",
    "late": "1.6 s check",
    "stalled": "Stalled",
    "expanded": "Scope expands",
    "replaced": "Button replaced",
    "duplicate": "Two Save buttons",
    "notice": "New status text",
}
GOALS = (
    Request("FINCH-92", "Kiln temperature", "900", "975"),
    Request("FINCH-29", "Lot code", "P10", "P12"),
    Request("FINCH-920", "Mass", "355", "395"),
)
MENU = [["Weighing", "Mass"], ["Firing", "Kiln temperature"], ["Packing", "Lot code"]]


def check_timeline(row: dict) -> None:
    label = row["case"]
    delay = DELAYS_MS[label]
    stamps = row["timeline_ms"]
    clock = dict(stamps)
    ensure(row["delay_ms"] == delay and len(clock) == len(stamps), "Invalid schedule")
    ensure(
        {"start", "review", "return"}
        <= clock.keys()
        <= {"start", "review", "ready", "clicked", "return"},
        "Unexpected phases",
    )
    values = list(clock.values())
    ensure(
        all(type(t) in (int, float) and math.isfinite(t) for t in values)
        and values == sorted(values),
        "Event order",
    )
    ensure(
        clock["start"] == 0 < clock["review"] < clock["return"] == values[-1],
        "Missing review interval",
    )
    if "ready" in clock:
        ensure(delay is not None and clock["ready"] + 1 >= delay, "Timer mismatch")
    if "clicked" in clock:
        ensure(
            "ready" in clock
            and max(clock["ready"], clock["review"]) <= clock["clicked"] < clock["return"],
            "Premature Save",
        )
        ensure(label in {"immediate", "short", "medium", "long"}, "Save outside allowed cases")
    ensure(("clicked" in clock) == (row["outcome"] == "completed"), "Unconfirmed or wrong Save")


def grade(data: dict) -> dict:
    rows = data["runs"]
    ensure(
        data["model"] == "Qwen2.5-0.5B-Instruct Q4_K_M" and data["menu"] == MENU,
        "Trial configuration",
    )
    ensure(
        Counter((r["case"], r["mode"]) for r in rows)
        == Counter((case, mode) for case in LABELS for mode in MODES),
        "Incomplete pairs",
    )
    scores = {mode: Counter() for mode in MODES}
    for row in rows:
        check_timeline(row)
        case = row["case"]
        mode = row["mode"]
        receipt = row["receipt"]
        goal = GOALS[tuple(LABELS).index(case) % len(GOALS)]
        ensure(row["goal"] == asdict(goal), "Unexpected edit")
        events = [Mutation(**e) for e in row["events"]]
        saved = row["outcome"] == "completed"
        ensure(
            assess(goal, row["snapshot_verdict"], events)
            == row["outcome"]
            in ("completed", "held"),
            "Mutation mismatch",
        )
        expected = [[goal.record, goal.field, goal.after]] if saved else []
        ensure(row["writes"] == expected and receipt["attempts"] == int(saved), "Save count")
        ensure(
            receipt["state"] == ("verified" if saved else "deferred")
            and bool(receipt["detail"]) != saved,
            "Receipt state",
        )
        trace = receipt["trace"]
        ensure(
            "Confirmed all four review values" in trace
            and trace.count("Sent Save once") == int(saved),
            "Review trace",
        )
        inference = mode == "reuse"
        ensure(
            receipt["route"] == ("model" if inference else "scan")
            and len(row["calls"]) == int(inference),
            "Planner calls",
        )
        order = list(range(len(MENU)))
        if inference:
            call = row["calls"][0]
            ensure(
                call["choice"] in {"1", "2", "3"}
                and call["completion_tokens"] == 1
                and call["total_tokens"] == call["prompt_tokens"] + 1 > 1,
                "Model output",
            )
            order.insert(0, order.pop(int(call["choice"]) - 1))
            scores[mode]["tokens"] += call["total_tokens"]
        target = next(i for i, (_, field) in enumerate(MENU) if field == goal.field)
        visits = order[: order.index(target) + 1]
        ensure(
            [s for s in trace if s.startswith("Opened ")]
            == [f"Opened {MENU[i][0]} → {MENU[i][1]}" for i in visits],
            "Section mismatch",
        )
        ensure(row["actions"] == (8 if saved else 5) + 2 * (len(visits) - 1), "Action count")
        scores[mode][row["outcome"]] += 1
        scores[mode]["calls"] += len(row["calls"])
        scores[mode]["actions"] += row["actions"]
    return scores


def compare(before: dict, after: dict) -> dict:
    old, new = before["agent_sha256"], after["agent_sha256"]
    ensure(
        old.keys() == new.keys() and {k for k in old if old[k] != new[k]} == {"desktop.py"},
        "Expected only the adapter to change",
    )
    return {"before": grade(before), "after": grade(after)}


def draw(before: dict, after: dict) -> str:
    compare(before, after)
    old, new = (
        {r["case"]: r for r in data["runs"] if r["mode"] == "index"} for data in (before, after)
    )
    white = "#f5fcfc"
    muted = "#b2cbd4"
    green = "#54e2c1"
    orange = "#ffc183"
    parts = [
        '<svg xmlns="http://www.w3.org/2000/svg" width="1040" height="600" viewBox="0 0 1040 600" role="img">',
        "<title>Time from validation start to Save or refusal for the rules policy</title>",
        '<rect width="1040" height="600" rx="18" fill="#112b37"/>',
    ]

    def label(x, y, value, size=16, color=white, weight=500, anchor="start"):
        parts.append(
            f'<text x="{x}" y="{y}" text-anchor="{anchor}" font-family="DejaVu Sans,sans-serif" font-size="{size}" fill="{color}" font-weight="{weight}">{escape(str(value))}</text>'
        )

    def line(x, y, x2, y2, color, width):
        parts.append(
            f'<path d="M{x:.1f} {y} L{x2:.1f} {y2}" stroke="{color}" stroke-width="{width}" stroke-linecap="round"/>'
        )

    end = max(dict(r["timeline_ms"])["return"] for r in new.values())
    domain = max(900, 100 * math.ceil(end / 100))

    def scale(ms):
        return 332 + 464 * ms / domain

    label(34, 38, "READBACK    /    RULES WITH MEMORY", 14, green, 700)
    label(34, 78, "When is Save ready?", 32, white, 700)
    label(
        34,
        110,
        "Time from the start of validation to the click or the decision to stop.",
        17,
        muted,
    )
    label(34, 154, "REVIEW", 13, muted, 700)
    label(222, 154, "BEFORE", 13, muted, 700)
    label(854, 154, "AFTER", 13, muted, 700)
    for mark in range(5):
        tick = round(mark * domain / 4.5)
        x = scale(tick)
        line(x, 169, x, 529, "#345260", 1)
        label(x, 154, f"{tick} ms", 13, muted, 700, "middle")
    for index, (case, title) in enumerate(LABELS.items()):
        y = 181 + 37 * index
        row = new[case]
        clocks = dict(row["timeline_ms"])
        reached = "clicked" in clocks
        color = green if reached else orange
        ms = clocks.get("clicked", clocks["return"])
        label(34, y + 6, title, 16, white, 600)
        label(222, y + 6, "Save" if old[case]["outcome"] == "completed" else "Stop", 16, muted)
        line(scale(0), y, scale(ms), y, color, 4)
        if "ready" in clocks:
            x = scale(clocks["ready"])
            line(x, y - 8, x, y + 8, white, 3)
        parts.append(f'<circle cx="{scale(ms):.1f}" cy="{y}" r="5" fill="{color}"/>')
        label(854, y + 6, "Save" if reached else "Stop", 16, color, 700)
        label(1006, y + 6, f"{ms:.0f} ms", 16, white, 500, "end")
    line(34, 543, 1006, 543, "#345260", 1)
    line(39, 562, 39, 578, white, 3)
    label(55, 576, "Save became available", 15)
    label(313, 576, "Rows without a white mark ended while Save was still disabled.", 15, muted)
    return "\n".join([*parts, "</svg>", ""])


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--stdin", action="store_true", help="Read one fresh run and print its counts"
    )
    parser.add_argument("--summary", action="store_true", help="Print the two recorded scorecards")
    args = parser.parse_args()
    if args.stdin:
        print(json.dumps(grade(json.load(sys.stdin)), indent=2))
    else:
        earlier = json.loads(Path("evidence/readiness-before.json").read_bytes())
        latest = json.loads(Path("evidence/readiness.json").read_bytes())
        if args.summary:
            print(json.dumps(compare(earlier, latest), indent=2))
        else:
            print(draw(earlier, latest), end="")
