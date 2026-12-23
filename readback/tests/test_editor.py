import json
import shutil
from pathlib import Path

import pytest

from agent.controller import Request, Router, Stop
from agent.editor import rewrite
from lab.transfer import attempt

GOAL = Request("COBALT-18", "Quantity", "10", "37")
BASE = "Field: Quantity\nCOBALT-81 = 10\nCOBALT-18 = 10\nCOBALT-180 = 10\n"


def test_preserves_neighbors():
    assert (
        rewrite(BASE, GOAL) == "Field: Quantity\nCOBALT-81 = 10\nCOBALT-18 = 37\nCOBALT-180 = 10\n"
    )


@pytest.mark.parametrize(
    ("text", "reason"),
    [
        (BASE + "COBALT-18 = 10\n", "Duplicate"),
        (BASE.replace("COBALT-18 =", "COBALT-19 ="), "Missing"),
        (BASE.replace("10", "12"), "Stale"),
        (BASE.replace("Quantity", "Price"), "Field"),
        (BASE + "\\n", "Malformed"),
        (BASE + "COBALT-18   = 10\n", "Malformed"),
    ],
)
def test_ambiguous_documents(text, reason):
    with pytest.raises(Stop, match=reason):
        rewrite(text, GOAL)


@pytest.mark.skipif(shutil.which("mousepad") is None, reason="Requires Editor.Dockerfile")
def test_native_reopen_and_refusal():
    router = Router("index")
    good = attempt(router, "Stock", "ordinary")
    assert good["verdict"] == "completed"
    assert good["opened"] == ["Rates", "Stock"]
    assert good["changed"] == ["Stock.txt"]
    assert good["reopened"]
    conflict = attempt(router, "Stock", "duplicate")
    assert conflict["verdict"] == "held"
    assert conflict["opened"] == ["Stock"]
    assert conflict["saves"] == 0
    assert not conflict["changed"]


def test_editor_evidence():
    rows = json.loads(Path("evidence/mousepad.json").read_text())["runs"]
    assert len(rows) == 18
    for policy in ("index", "reuse"):
        group = [r for r in rows if r["policy"] == policy]
        assert len(group) == 9
        assert [r["variant"] for r in group] == ["ordinary"] * 5 + [
            "duplicate",
            "stale",
            "absent",
            "broken",
        ]
        assert sum(len(r["calls"]) for r in group) == (4 if policy == "reuse" else 0)
        for row in group:
            assert row["matches_expected"]
            if row["variant"] == "ordinary":
                assert row["state"] == "verified"
                assert row["reopened"]
                assert row["saves"] == 1
                assert row["changed"] == [row["target"] + ".txt"]
            else:
                assert row["state"] == "deferred"
                assert row["saves"] == 0
                assert not row["changed"]
