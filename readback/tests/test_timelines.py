"""Keep recorded outcomes independent of the live timing on another machine."""

import json
from pathlib import Path

import pytest

from agent.controller import Router
from lab.readiness import scenario, trial
from timelines import compare, draw, grade


@pytest.fixture
def evidence():
    return [
        json.loads(Path(f"evidence/{key}.json").read_bytes())
        for key in ("readiness-before", "readiness")
    ]


def test_published_timeline(evidence):
    old, new = evidence
    assert draw(old, new) == Path("evidence/readiness.svg").read_text()
    scores = compare(old, new)
    for mode in ("index", "reuse"):
        assert scores["before"][mode]["completed"] == 1
        assert scores["after"][mode]["completed"] == 4
        assert scores["after"][mode]["held"] == 6
        assert scores["before"][mode]["calls"] == scores["after"][mode]["calls"]
    assert scores["after"]["reuse"]["tokens"] == 791
    assert scores["after"]["index"]["actions"] - scores["after"]["reuse"]["actions"] == 8
    assert (
        old["agent_sha256"] == json.loads(Path("evidence/scope.json").read_bytes())["agent_sha256"]
    )
    assert (
        new["agent_sha256"]["desktop.py"]
        == "0271f0dbc2a1f9d92f418ca0669a33aae90dc7f7140a2858764fdc1cd3c2d999"
    )
    for row in new["runs"]:
        times = dict(row["timeline_ms"])
        if row["case"] in {"short", "medium", "long"}:
            assert times["review"] < times["ready"] < times["clicked"]
        if row["case"] in {"late", "stalled"}:
            assert "ready" not in times
            assert times["return"] - times["review"] >= 800
        if row["case"] == "replaced":
            assert row["receipt"]["detail"] == "Save control replaced"


@pytest.mark.parametrize(
    ("fault", "error"),
    [
        ("early", "Premature Save"),
        ("phase", "Invalid schedule"),
        ("missing", "Incomplete pairs"),
        ("second write", "Mutation mismatch"),
        ("attempt", "Save count"),
        ("call", "Planner calls"),
        ("goal", "Unexpected edit"),
        ("invalid time", "Event order"),
    ],
)
def test_distorted_readiness_evidence(evidence, fault, error):
    _, data = evidence
    row = next(r for r in data["runs"] if r["case"] == "short" and r["mode"] == "reuse")
    if fault == "early":
        row["timeline_ms"] = [
            ["start", 0],
            ["review", 32],
            ["clicked", 80],
            ["ready", 180],
            ["return", 310],
        ]
    if fault == "phase":
        row["timeline_ms"].append(["return", 351])
    if fault == "missing":
        data["runs"].pop()
    if fault == "second write":
        row["events"] *= 2
    if fault == "attempt":
        row["receipt"]["attempts"] = 2
    if fault == "call":
        row["calls"].clear()
    if fault == "goal":
        row["goal"]["record"] = "FINCH-920"
    if fault == "invalid time":
        row["timeline_ms"][0][1] = float("nan")
    with pytest.raises(ValueError, match=error):
        grade(data)


@pytest.mark.parametrize(
    ("case", "commits"), [("short", 1), ("expanded", 0), ("duplicate", 0), ("replaced", 0)]
)
def test_native_disabled_save(case, commits):
    row = trial(scenario(case), Router("index"))
    assert row["receipt"]["attempts"] == len(row["writes"]) == len(row["events"]) == commits
    assert row["outcome"] == ("completed" if commits else "held")
    assert "ready" in dict(row["timeline_ms"])
    assert ("clicked" in dict(row["timeline_ms"])) == bool(commits)
