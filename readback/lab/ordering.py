"""How much does prior navigation help when the menu stays put or changes?"""

import json
from dataclasses import replace

from agent.controller import Request, Router

from .cases import Case

# Each target occupies one of the four positions. A prefix of the other labels
# is learned from actual verified edits. No target field is in that prefix.
PANELS = (
    (("Freight", "Crates"), "Priority", "Depot", "Shift"),
    ("Surface", ("Finish", "Coating"), "Pattern", "Width"),
    ("Section", "Font", ("Typesetting", "Line spacing"), "Margin"),
    ("Condition", "Village", "Collector", ("Excavation", "Depth")),
)
ROWS = ("TILE-96", "TILE-69", "TILE-960")
POLICIES = (("index", False), ("index", True), ("reuse", False), ("reuse", True))
VARIANTS = ("stable", "moved", "stale")


def scenarios():
    for position, panel in enumerate(PANELS):
        menu = tuple((item, item) if isinstance(item, str) else item for item in panel)
        labels = [label for label, field in menu if label == field]
        moved = list(menu)
        i = next(i for i, pair in enumerate(menu) if pair[0] == labels[0])
        moved[i] = (labels[0], menu[position][1])
        moved[position] = (menu[position][0], labels[0])
        for count in range(1, 4):
            key = f"position-{position + 1}-known-{count}"
            prior = Request(ROWS[0], labels[count - 1], "4", "6")
            warmup = Case(f"{key}-seed", prior, menu, ROWS)
            goal = Request(ROWS[1], menu[position][1], "11", "23")
            stable = Case(f"{key}-stable", goal, menu, ROWS)
            changed = replace(stable, key=f"{key}-moved", menu=tuple(moved))
            stale = replace(changed, key=f"{key}-stale", fault="stale value")
            yield warmup, (stable, changed, stale)


def experiment() -> None:
    from agent.model import Ranker

    from .run import dump, once

    model = Ranker()
    runs = []

    def measure(case, router):
        calls = len(model.calls)
        row = once(case, router)
        row.pop("elapsed_ms")
        row["prefer_unseen"] = router.prefer_unseen
        row["calls"] = [
            {k: v for k, v in call.items() if k != "ms"} for call in model.calls[calls:]
        ]
        runs.append(row)

    for index, (warmup, probes) in enumerate(scenarios()):
        if index % 3 == 0:
            seed = Router("index")
        measure(warmup, seed)
        if runs[-1]["outcome"] != "completed" or runs[-1]["state"] != "verified":
            raise SystemExit(f"Failed warmup: {warmup.key}")
        for n, probe in enumerate(probes):
            offset = (index + n) % len(POLICIES)
            for mode, prefer in POLICIES[offset:] + POLICIES[:offset]:
                router = Router(
                    mode,
                    model if mode == "reuse" else None,
                    learned=seed.learned.copy(),
                    prefer_unseen=prefer,
                )
                measure(probe, router)
    data = {"model": "Qwen2.5-0.5B-Instruct Q4_K_M", "runs": runs}
    dump("results.json", (json.dumps(data, ensure_ascii=False, indent=2) + "\n").encode())
    if any(r["outcome"] == "wrong" for r in runs):
        raise SystemExit("Wrong change. Inspect the recorded trials.")
