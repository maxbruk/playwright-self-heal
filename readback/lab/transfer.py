"""Mousepad transfer trial. The judge checks directory bytes after both processes exit."""

import json
import subprocess
import sys
from dataclasses import asdict, replace
from pathlib import Path
from tempfile import TemporaryDirectory

from agent.controller import Request, Router
from agent.editor import edit

from .run import dump

SHEETS = {
    "Rates": ("Price", "24", "31"),
    "Stock": ("Quantity", "10", "37"),
    "Shipping": ("Destination", "Lyon", "Rome"),
    "People": ("Manager", "Alex", "Mika"),
}


def materialize(root: Path, target: str, variant: str) -> dict:
    expected = {}
    for name, (field, old, new) in SHEETS.items():
        header = f"Field: {field}\n"
        text = header + f"COBALT-81 = {old}\nCOBALT-18 = {old}\nCOBALT-180 = {old}\n"
        if name == target:
            if variant == "duplicate":
                text += f"COBALT-18 = {old}\n"
            if variant == "stale":
                text = text.replace(f"COBALT-18 = {old}", "COBALT-18 = updated")
            if variant == "absent":
                text = text.replace(f"COBALT-18 = {old}\n", "")
            if variant == "broken":
                text += "Unrecognized suffix\n"
        (root / f"{name}.txt").write_bytes(text.encode())
        correct = text
        if name == target and variant == "ordinary":
            correct = header + f"COBALT-81 = {old}\nCOBALT-18 = {new}\nCOBALT-180 = {old}\n"
        expected[name + ".txt"] = correct.encode()
    return expected


def read_files(root: Path) -> dict:
    return {p.name: p.read_bytes() for p in root.iterdir()}


def frame(stage: str):
    path = Path("/tmp/mousepad.png")
    subprocess.run(["scrot", "-o", str(path)], check=True)
    dump(f"mousepad-{stage}.png", path.read_bytes())


def attempt(router: Router, name: str, variant: str, capture=False) -> dict:
    with TemporaryDirectory(prefix="rb-") as tmp:
        work = Path(tmp)
        expected = materialize(work, name, variant)
        before = read_files(work)
        goal = Request("COBALT-18", *SHEETS[name])
        provisional = replace(router, learned=router.learned.copy())
        result = edit(work, tuple(SHEETS), goal, provisional, frame if capture else None)
        after = read_files(work)
    changed = sorted(k for k in set(before) | set(after) if before.get(k) != after.get(k))
    clean = expected == after
    completed = (
        clean
        and result.state == "verified"
        and result.saves == 1
        and result.reopened
        and variant == "ordinary"
    )
    if completed:
        router.learned.update(provisional.learned)
    held = (
        clean
        and result.state == "deferred"
        and not result.saves
        and not changed
        and variant != "ordinary"
    )
    return {
        "policy": router.mode,
        "target": name,
        "variant": variant,
        "goal": asdict(goal),
        **asdict(result),
        "changed": changed,
        "matches_expected": clean,
        "verdict": "completed" if completed else "held" if held else "failed",
    }


def experiment(screenshot: bool = False):
    from agent.model import Ranker

    model = Ranker()
    runs = []
    for mode in ("index", "reuse"):
        router = Router(mode, model)
        for name, variant in [
            *((n, "ordinary") for n in ("Stock", "Shipping", "People", "Rates")),
            ("Stock", "ordinary"),
            ("Stock", "duplicate"),
            ("Stock", "stale"),
            ("Rates", "absent"),
            ("People", "broken"),
        ]:
            calls = len(model.calls)
            row = attempt(router, name, variant, screenshot and mode == "reuse" and len(runs) == 9)
            row["calls"] = model.calls[calls:]
            runs.append(row)
            print(row["policy"], name, variant, row["verdict"], row["reason"], file=sys.stderr)
    version = subprocess.check_output(["dpkg-query", "-W", "-f=${Version}", "mousepad"], text=True)
    dump(
        "mousepad.json" if screenshot else "results.json",
        (json.dumps({"mousepad": version, "runs": runs}, indent=2) + "\n").encode(),
    )
    if not all(r["verdict"] in ("completed", "held") for r in runs):
        raise SystemExit("Transfer trial has unexpected outcomes")
