import json
import sys
from collections import Counter
from pathlib import Path
from types import SimpleNamespace

import pytest

import costs
from agent.controller import Router
from agent.ondemand import OnDemand
from lab.workloads import POLICIES, REPEATS, WORKLOADS, schedule


def test_ranker_only_starts_at_first_unresolved_menu(monkeypatch):
    starts = []

    class FakeRanker:
        def __init__(self):
            starts.append(1)
            self.calls = []

        def __call__(self, field, menu):
            self.calls.append({"total_tokens": 10})
            return 1

    monkeypatch.setitem(sys.modules, "agent.model", SimpleNamespace(Ranker=FakeRanker))
    model = OnDemand()
    router = Router("reuse", model)
    choices = ("Finance", "Tailoring")
    router.learned["Fabric", choices] = "Tailoring"
    assert router.route("Finance", choices) == ("exact", ["Finance", "Tailoring"])
    assert router.route("Fabric", choices) == ("memory", ["Tailoring", "Finance"])
    assert model.usage() == {"loaded": False, "calls": 0, "tokens": 0, "load_ms": 0, "rank_ms": 0}
    assert not starts
    assert router.route("Texture", choices) == ("model", ["Tailoring", "Finance"])
    assert router.route("Weave", choices) == ("model", ["Tailoring", "Finance"])
    assert starts == [1]
    assert model.usage()["calls"] == 2
    assert model.usage()["tokens"] == 20


def test_balanced_order():
    order = schedule()
    for name in WORKLOADS:
        for policy in POLICIES:
            slots = [
                idx % len(POLICIES)
                for idx, (_, w, p) in enumerate(order)
                if (name, policy) == (w, p)
            ]
            assert sorted(slots) == list(range(REPEATS))
        groups = Counter(
            (idx // len(POLICIES)) % len(WORKLOADS)
            for idx, (_, w, _) in enumerate(order)
            if w == name
        )
        assert groups == dict.fromkeys(range(len(WORKLOADS)), len(POLICIES))


@pytest.fixture
def profile():
    return json.loads(Path("evidence/costs.json").read_bytes())


def test_cost_chart(profile):
    assert costs.draw(profile) == Path("evidence/costs.svg").read_text()
    for batch in profile["batches"]:
        measured = costs.metrics(batch)
        assert measured["other_ms"] >= 0
        parts = ("ui_ms", "rank_ms", "load_ms", "judge_ms", "other_ms")
        assert sum(measured[k] for k in parts) == pytest.approx(measured["wall_ms"])


@pytest.mark.parametrize(
    ("idx", "field", "value", "error"),
    [
        (0, "tokens", 1, "Inference count"),
        (0, "released", False, "Unreleased batch"),
        (0, "driver_peak_kib", -1, "Invalid driver_peak_kib"),
        (0, "wall_ns", 1, "Batch time mismatch"),
        (1, "model_load_ns", 0, "Unexpected model load"),
        (2, "model_load_ns", 100, "Unexpected model load"),
        (4, "calls", 0, "Inference count"),
        (6, "policy", "eager", "Schedule mismatch"),
    ],
)
def test_inconsistent_accounting(profile, idx, field, value, error):
    profile["batches"][idx][field] = value
    with pytest.raises(ValueError, match=error):
        costs.validate(profile)


@pytest.mark.parametrize(
    ("field", "value", "error"),
    [
        ("field", "Wrong", "Edit mismatch"),
        ("outcome", "unconfirmed", "Edit mismatch"),
        ("mutation_count", 2, "Edit mismatch"),
        ("rank_ns", 0, "Rank accounting"),
        ("ui_ns", -1, "Invalid ui_ns"),
        ("judge_ns", False, "Invalid judge_ns"),
        ("inline_load_ns", 0, "Inline load mismatch"),
        ("route", "memory", "Unexpected route"),
    ],
)
def test_invalid_edit(profile, field, value, error):
    profile["batches"][4]["edits"][0][field] = value
    with pytest.raises(ValueError, match=error):
        costs.validate(profile)
