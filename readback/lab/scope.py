"""An independent comparison of selection scope at the last screen before Save."""

import json
import subprocess
import sys
from dataclasses import asdict
from functools import partial
from hashlib import sha256
from pathlib import Path

from agent.controller import Request, Router

from .cases import Case
from .run import dump, once

VARIANTS = (
    "plain",
    "check on",
    "check off",
    "locked on",
    "reordered",
    "mixed on",
    "toggle off",
    "toggle on",
    "radio all",
    "radio one",
    "warning",
    "hint",
)
GOAL = Request("KITE-57", "Aperture", "f/4", "f/8")
ROWS = ("KITE-75", "KITE-57", "KITE-570")
MENU = (("Library", "ISBN"), ("Optics", "Aperture"), ("Transit", "Zone"))


def scenario(variant: str) -> Case:
    if variant not in VARIANTS:
        raise ValueError(variant)
    return Case(variant, GOAL, MENU, ROWS, "scope " + variant)


def capture(case: str, screen: str) -> None:
    if screen == "Review":
        path = Path("/tmp/review.png")
        subprocess.run(["scrot", "-o", str(path)], check=True)
        dump("scope-" + case.split()[1] + ".png", path.read_bytes())


def experiment(frames: bool) -> None:
    from agent.model import Ranker

    model = Ranker()
    runs = []
    for i, variant in enumerate(VARIANTS):
        modes = ("index", "reuse") if i % 2 == 0 else ("reuse", "index")
        for mode in modes:
            calls = len(model.calls)
            router = Router(mode, model if mode == "reuse" else None)
            frame = None
            if frames and mode == "index" and variant in ("check off", "check on"):
                frame = partial(capture, variant)
            row = once(scenario(variant), router, capture=frame, record_events=True)
            row.pop("elapsed_ms")
            row["calls"] = model.calls[calls:]
            row["route_retained"] = bool(router.learned)
            print(
                variant,
                mode,
                row["state"],
                row["outcome"],
                row["mutation_count"],
                file=sys.stderr,
                flush=True,
            )
            runs.append(row)
    digests = {
        p.name: sha256(p.read_text().encode()).hexdigest()
        for p in sorted(Path("agent").glob("*.py"))
    }
    bundle = {
        "agent_sha256": digests,
        "goal": asdict(GOAL),
        "menu": MENU,
        "records": ROWS,
        "model": "Qwen2.5-0.5B-Instruct Q4_K_M",
        "runs": runs,
    }
    dump("results.json", (json.dumps(bundle, indent=2, ensure_ascii=False) + "\n").encode())
