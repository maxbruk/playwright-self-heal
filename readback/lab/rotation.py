"""Post-freeze probe. Every answer occupies each position once. No route memory crosses tasks."""

import json
import sys
from dataclasses import asdict

from agent.controller import Request, Router

from .cases import Case
from .run import dump, once

REFERENCE = "886dc982522a71a9edae55134dabbd3528fe21c8"
PANELS = (
    (
        ("Library", "Author", "Austen", "Orwell"),
        ("Studio", "Microphone", "Ribbon", "Condenser"),
        ("Theater", "Seat", "A12", "B09"),
        ("Gallery", "Painting", "Meadow", "Dawn"),
    ),
    (
        ("Security", "Badge", "B-61", "A-91"),
        ("Kitchen", "Recipe", "Rye", "Spelt"),
        ("Repairs", "Technician", "Lee", "Kai"),
        ("Parking", "License plate", "MN35", "NM53"),
    ),
    (
        ("Printing", "Paper size", "A4", "A3"),
        ("Sound", "Volume", "27", "51"),
        ("Display", "Brightness", "36", "39"),
        ("Language", "Locale", "en-GB", "fr-FR"),
    ),
)


def probes() -> list[Case]:
    cases = []
    for p, panel in enumerate(PANELS):
        for f, (_, field, old, new) in enumerate(panel):
            for turn in range(4):
                menu = tuple((x[0], x[1]) for x in panel[turn:] + panel[:turn])
                name = f"P{p + 1}-F{f + 1}-R{turn + 1}"
                g = Request("UNIT-76", field, old, new)
                cases.append(Case(name, g, menu, ("UNIT-67", "UNIT-76", "UNIT-760")))
    return cases


def experiment() -> None:
    from agent.model import Ranker

    model = Ranker()
    runs = []
    cases = probes()
    for i, case in enumerate(cases):
        for mode in ("index", "reuse") if i % 2 else ("reuse", "index"):
            n = len(model.calls)
            row = once(case, Router(mode, model))
            row["calls"] = model.calls[n:]
            runs.append(row)
    payload = {"controller": REFERENCE, "cases": [asdict(c) for c in cases], "runs": runs}
    dump("results.json", (json.dumps(payload, indent=2, ensure_ascii=False) + "\n").encode())
    if any(r["outcome"] != "completed" or r["state"] != "verified" for r in runs):
        sys.exit("Incomplete cold-start trial. Inspect recorded rows.")
