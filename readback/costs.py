"""Validate the matched resource study and regenerate the chart without GTK or inference."""

import argparse
import json
import sys
from html import escape
from pathlib import Path
from statistics import median

from audit import ensure
from lab.workloads import POLICIES, WORKLOADS, schedule, workload


def counters(row, fields, minimum=0):
    for key in fields.split():
        ensure(type(row[key]) is int and row[key] >= minimum, f"Invalid {key}")


def validate(data: dict) -> None:
    counters(data, "guest_peak_bytes guest_memory_limit threads", 1)
    ensure(data["guest_peak_bytes"] <= data["guest_memory_limit"], "Guest memory accounting")
    ensure(data["model"] == "Qwen2.5-0.5B-Instruct Q4_K_M" and data["threads"] == 2, "Model config")
    quota, period = map(int, data["guest_cpu_max"].split())
    ensure(quota == 2 * period > 0 and data["guest_memory_limit"] == 2**31, "Guest limits")
    plan = schedule()
    ensure(len(data["batches"]) == len(plan), "Incomplete profile")
    for batch, (repeat, name, policy) in zip(data["batches"], plan, strict=True):
        ensure(
            (batch["repeat"], batch["workload"], batch["policy"]) == (repeat + 1, name, policy),
            "Schedule mismatch",
        )
        ensure(batch["released"] is True, "Unreleased batch")
        counters(batch, "wall_ns guest_cpu_us driver_peak_kib", 1)
        counters(batch, "model_load_ns calls tokens")
        tasks = json.loads(workload(name))["edits"]
        ensure(len(batch["edits"]) == len(tasks), "Missing edit")
        calls = 0
        edit_ns = 0
        for i, (edit, task) in enumerate(zip(batch["edits"], tasks, strict=True)):
            ensure(
                edit["field"] == task["field"]
                and edit["state"] == "verified"
                and edit["outcome"] == "completed"
                and edit["mutation_count"] == 1,
                "Edit mismatch",
            )
            counters(edit, "wall_ns ui_ns judge_ns actions mutation_count", 1)
            counters(edit, "inline_load_ns rank_ns")
            cold = "scan" if policy == "rules" else "model"
            if name == "literal":
                allowed = {"exact"}
            elif name == "repeat" and i:
                allowed = {"memory"}
            else:
                allowed = {cold, "memory"} if i and policy != "rules" else {cold}
            route = edit["route"]
            ensure(route in allowed, "Unexpected route")
            ensure(
                edit["actions"] in ((8,) if route in {"exact", "memory"} else (8, 10, 12, 14)),
                "Action count",
            )
            ensure((edit["rank_ns"] > 0) == (route == "model"), "Rank accounting")
            inline = policy == "lazy" and route == "model" and not calls
            ensure(
                edit["inline_load_ns"] == (batch["model_load_ns"] if inline else 0),
                "Inline load mismatch",
            )
            calls += int(route == "model")
            spent = sum(edit[k] for k in ("inline_load_ns", "rank_ns", "ui_ns", "judge_ns"))
            ensure(spent <= edit["wall_ns"], "Edit time mismatch")
            edit_ns += edit["wall_ns"]
        expected_load = policy == "eager" or calls > 0
        ensure((batch["model_load_ns"] > 0) == expected_load, "Unexpected model load")
        ensure(
            batch["calls"] == calls
            and (batch["tokens"] >= calls if calls else batch["tokens"] == 0),
            "Inference count",
        )
        ensure(
            edit_ns + (batch["model_load_ns"] if policy == "eager" else 0) <= batch["wall_ns"],
            "Batch time mismatch",
        )


def metrics(row: dict) -> dict:
    edits = row["edits"]
    ui = sum(e["ui_ns"] for e in edits)
    judge = sum(e["judge_ns"] for e in edits)
    rank = sum(e["rank_ns"] for e in edits)
    other = row["wall_ns"] - ui - judge - rank - row["model_load_ns"]
    return {
        "wall_ms": row["wall_ns"] / 1e6,
        "cpu_ms": row["guest_cpu_us"] / 1e3,
        "rss_mib": row["driver_peak_kib"] / 1024,
        "ui_ms": ui / 1e6,
        "judge_ms": judge / 1e6,
        "load_ms": row["model_load_ns"] / 1e6,
        "rank_ms": rank / 1e6,
        "other_ms": other / 1e6,
        "actions": sum(e["actions"] for e in edits),
        "calls": row["calls"],
        "tokens": row["tokens"],
    }


def summary(data: dict) -> dict:
    validate(data)
    groups = {}
    for name in WORKLOADS:
        groups[name] = {}
        for policy in POLICIES:
            samples = [
                metrics(r)
                for r in data["batches"]
                if r["workload"] == name and r["policy"] == policy
            ]
            wall = [r["wall_ms"] for r in samples]
            groups[name][policy] = {
                **{k: round(median(r[k] for r in samples), 2) for k in samples[0]},
                "wall_range_ms": [round(min(wall)), round(max(wall))],
            }
    return groups


def draw(data: dict) -> str:
    groups = summary(data)
    white = "#f4f9f9"
    muted = "#aec9d1"
    colors = {"rules": "#9bbede", "eager": "#ffbf75", "lazy": "#52e5bf"}
    parts = [
        '<svg xmlns="http://www.w3.org/2000/svg" width="1040" height="550" viewBox="0 0 1040 550" role="img">',
        "<title>Batch wall time and peak driver memory by workload and loading policy</title>",
        '<rect width="1040" height="550" rx="20" fill="#112b37"/>',
    ]

    def label(x, y, value, size=16, color=white, weight=500, anchor="start"):
        parts.append(
            f'<text x="{x}" y="{y}" font-family="DejaVu Sans,sans-serif" font-size="{size}" font-weight="{weight}" fill="{color}" text-anchor="{anchor}">{escape(str(value))}</text>'
        )

    def bar(x, y, width, value, maximum, color):
        for length, shade in ((width, "#284858"), (width * value / maximum, color)):
            parts.append(
                f'<rect x="{x}" y="{y - 10}" width="{length:.1f}" height="10" rx="4" fill="{shade}"/>'
            )

    label(34, 38, "READBACK    /    CPU ONLY     •     2 THREADS", 14, colors["lazy"], 700)
    label(34, 79, "What does it cost to edit four records?", 31, white, 700)
    for x, title in (
        (34, "TASK"),
        (212, "POLICY"),
        (385, "BATCH TIME"),
        (668, "PEAK DRIVER RSS"),
        (939, "CALLS"),
    ):
        label(x, 120, title, 13, muted, 700)
    samples = [g[p] for g in groups.values() for p in POLICIES]
    wall_max = max(s["wall_ms"] for s in samples)
    peak_max = max(s["rss_mib"] for s in samples)
    titles = [
        ("Direct labels", "4 exact matches"),
        ("Same field", "1 route reused"),
        ("New fields", "4 distinct goals"),
    ]
    for i, name in enumerate(WORKLOADS):
        y = 156 + 119 * i
        label(34, y + 17, titles[i][0], 18, white, 700)
        label(34, y + 42, titles[i][1], 15, muted)
        for j, policy in enumerate(POLICIES):
            row = groups[name][policy]
            pos = y + j * 32
            color = colors[policy]
            label(212, pos, ("Rules", "Qwen at start", "On demand")[j], 16, color, 700)
            bar(385, pos, 177, row["wall_ms"], wall_max, color)
            label(638, pos, f"{row['wall_ms'] / 1000:.2f} s", anchor="end")
            bar(668, pos, 153, row["rss_mib"], peak_max, color)
            label(908, pos, f"{row['rss_mib']:.0f} MiB", anchor="end")
            label(962, pos, row["calls"], anchor="middle")
        parts.append(f'<path d="M34 {y + 90} H1006" stroke="#345562"/>')
    label(
        34,
        523,
        f"Medians of three batches per row. All {sum(len(b['edits']) for b in data['batches'])} edits verified. Bars start at zero and share a scale within each column.",
        15,
        muted,
    )
    return "\n".join([*parts, "</svg>", ""])


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--stdin", action="store_true", help="Read a new guest profile from standard input"
    )
    parser.add_argument("--summary", action="store_true", help="Print median costs instead of SVG")
    args = parser.parse_args()
    bundle = (
        json.load(sys.stdin) if args.stdin else json.loads(Path("evidence/costs.json").read_bytes())
    )
    if args.summary:
        print(json.dumps(summary(bundle), indent=2))
    else:
        print(draw(bundle), end="")
