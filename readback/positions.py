"""Check the paired cold-start trial and render its per-field results."""

import json
from collections import Counter
from html import escape
from pathlib import Path

from audit import ensure


def inspect(bundle: dict) -> tuple[dict, dict]:
    cases = {row["key"]: row for row in bundle["cases"]}
    ensure(len(cases) == len(bundle["cases"]) == 48, "Expected 48 probes")
    rows = bundle["runs"]
    modes = ("index", "reuse")
    ensure(
        Counter((row["mode"], row["case"]) for row in rows)
        == Counter((m, k) for m in modes for k in cases),
        "Incomplete pairs",
    )
    tables = {mode: {} for mode in modes}
    for row in rows:
        case = cases[row["case"]]
        mode = row["mode"]
        menu, g = case["menu"], case["goal"]
        field = g["field"]
        position = [f for _, f in menu].index(field)
        visits = [t for t in row["trace"] if t.startswith("Opened ")]
        expected = list(range(4))
        if mode == "reuse":
            ensure(len(row["calls"]) == 1 and row["route"] == "model", "Expected cold start")
            call = row["calls"][0]
            ensure(call["completion_tokens"] == 1, "Expected one generated digit")
            expected.insert(0, expected.pop(int(call["choice"]) - 1))
        else:
            ensure(row["route"] == "scan" and not row["calls"], "Rule mismatch")
        expected = expected[: expected.index(position) + 1]
        ensure(
            visits == [f"Opened {menu[i][0]} → {menu[i][1]}" for i in expected], "Trace mismatch"
        )
        ensure(row["actions"] == 8 + 2 * (len(visits) - 1), "Action mismatch")
        ensure(
            row["outcome"] == "completed"
            and row["state"] == "verified"
            and row["attempts"] == 1
            and row["writes"] == [[g["record"], field, g["after"]]],
            "Write mismatch",
        )
        scores = tables[mode].setdefault(field, [0] * 4)
        ensure(not scores[position], "Position repeated")
        scores[position] = len(visits)
    stats = {}
    for mode, table in tables.items():
        ensure(len(table) == 12 and all(all(x) for x in table.values()), "Unbalanced positions")
        block = [r for r in rows if r["mode"] == mode]
        stats[mode] = {
            "first": sum(v.count(1) for v in table.values()),
            "stable": sum(v.count(1) == 4 for v in table.values()),
            "actions": sum(r["actions"] for r in block),
            "seconds": round(sum(r["elapsed_ms"] for r in block) / 1000, 1),
            "tokens": sum(c["total_tokens"] for r in block for c in r["calls"]),
        }
    return tables, stats


def draw(tables: dict, stats: dict) -> str:
    parts = [
        '<svg xmlns="http://www.w3.org/2000/svg" width="1040" height="538" viewBox="0 0 1040 538" role="img">',
        "<title>Number of sections inspected by Qwen with recovery for each position of the correct answer</title>",
        '<rect width="1040" height="538" rx="20" fill="#112b37"/>',
    ]

    def label(x, y, value, size=17, color="#f7fcff", weight=500, anchor="start"):
        parts.append(
            f'<text x="{x}" y="{y}" text-anchor="{anchor}" font-family="DejaVu Sans,sans-serif" font-size="{size}" fill="{color}" font-weight="{weight}">{escape(str(value))}</text>'
        )

    label(
        36,
        42,
        "READBACK     /     COLD START     /     48 MENUS    /    2 POLICIES",
        15,
        "#92dfcc",
        700,
    )
    label(36, 91, "What happens when the right section moves?", 34, "#ffffff", 700)
    label(
        36,
        129,
        "Each cell counts sections opened by Qwen with recovery. Green means it got there first.",
        19,
        "#c1d5de",
    )
    for col in range(2):
        x = 36 + col * 496
        label(x, 174, "Target field", 16, "#b3cbd9")
        for j, pos in enumerate(("1st", "2nd", "3rd", "4th")):
            label(x + 210 + j * 67, 174, pos, 16, "#b3cbd9", 500, "middle")
        for i, (name, scores) in enumerate(list(tables["reuse"].items())[col * 6 : col * 6 + 6]):
            y = 187 + i * 42
            label(x, y + 24, name, 17)
            for j, n in enumerate(scores):
                center = x + 210 + j * 67
                color = ("#84e9c7", "#d6e2ea", "#ffd095", "#ffab7f")[n - 1]
                parts.append(
                    f'<rect x="{center - 30}" y="{y}" width="60" height="34" rx="6" fill="{color}"/>'
                )
                label(center, y + 23, n, 18, "#112b37", 700, "middle")
    label(36, 478, "First choice correct", 16, "#b3cbd9")
    label(
        36,
        513,
        f"Qwen {stats['reuse']['first']}/48     •     Menu order {stats['index']['first']}/48",
        21,
        "white",
        700,
    )
    label(532, 478, "Correct first in all four positions", 16, "#b3cbd9")
    label(532, 513, f"{stats['reuse']['stable']} of 12 fields", 21, "white", 700)
    return "\n".join([*parts, "</svg>", ""])


if __name__ == "__main__":
    print(draw(*inspect(json.loads(Path("evidence/rotation.json").read_text()))), end="")
