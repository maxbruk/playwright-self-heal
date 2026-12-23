import json
from dataclasses import asdict
from pathlib import Path

import pytest

from lab.rotation import probes
from positions import draw, inspect


def cold():
    return json.loads(Path("evidence/rotation.json").read_text())


def test_published_rotation():
    bundle = cold()
    assert json.loads(json.dumps([asdict(c) for c in probes()])) == bundle["cases"]
    tables, stats = inspect(bundle)
    assert stats["index"]["first"] == 12
    assert stats["reuse"]["first"] == 29
    assert stats["reuse"]["stable"] == 3
    assert draw(tables, stats) == Path("evidence/positions.svg").read_text()


@pytest.mark.parametrize("edit", ["position", "trace", "memory", "save"])
def test_corrupt_probe(edit):
    bundle = cold()
    if edit == "trace":
        bundle["runs"][0]["trace"].clear()
    elif edit == "memory":
        bundle["runs"][0]["route"] = "memory"
    elif edit == "position":
        bundle["cases"][0]["menu"].reverse()
    else:
        bundle["runs"][0]["writes"].clear()
    with pytest.raises(ValueError, match=r"Trace|cold start|Write|Position"):
        inspect(bundle)
