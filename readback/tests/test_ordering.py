import json
from itertools import combinations, permutations
from pathlib import Path
from unittest.mock import Mock

import pytest

from agent.controller import Router, Stop
from agent.ondemand import OnDemand
from lab.batch import rehearse
from lab.run import once
from ordering import chart, savings, summarize

MENU = ("Freight", "Priority", "Depot", "Shift")
LABELS = tuple(sorted(MENU))


def test_all_subsets_keep_the_complete_menu_in_reach():
    for count in range(5):
        for seen in combinations(MENU, count):
            memory = {(name, LABELS): name for name in seen}
            for order in permutations(MENU):
                router = Router("index", learned=memory, prefer_unseen=True)
                _, choices = router.route("Crates", order)
                assert choices == sorted(order, key=lambda name: name in seen)


def test_model_cannot_select_a_deferred_label_by_index():
    planner = Mock(return_value=2)
    memory = {("Depot", LABELS): "Depot", ("A", LABELS): "Priority"}
    router = Router("reuse", planner, memory, prefer_unseen=True)
    with pytest.raises(Stop, match="Unknown choice"):
        router.route("Crates", MENU)
    planner.assert_called_once_with("Crates", ("Freight", "Shift"))
    planner.return_value = 1
    assert router.route("Crates", MENU) == ("model", ["Shift", "Freight", "Priority", "Depot"])


def test_prior_observations_are_scoped_to_identical_label_sets():
    planner = Mock(return_value=0)
    memory = {("Earlier", ("Freight", "Other")): "Freight"}
    router = Router("reuse", planner, memory, prefer_unseen=True)
    assert router.route("Crates", MENU) == ("model", list(MENU))
    planner.assert_called_once_with("Crates", MENU)


def test_positive_memory_and_literal_match_take_precedence():
    router = Router("index", learned={("Crates", LABELS): "Depot"}, prefer_unseen=True)
    assert router.route("Crates", MENU) == ("memory", ["Depot", "Freight", "Priority", "Shift"])
    assert router.route("Depot", MENU) == ("exact", ["Depot", "Freight", "Priority", "Shift"])


def test_single_remaining_section_requires_no_model_and_keeps_fallbacks():
    model = OnDemand()
    assert Router("reuse", model, prefer_unseen=True).route("Crates", ("Freight",)) == (
        "single",
        ["Freight"],
    )
    memory = {(name, LABELS): name for name in MENU[1:]}
    assert Router("reuse", model, memory, prefer_unseen=True).route("Crates", MENU[::-1]) == (
        "unseen",
        ["Freight", "Shift", "Depot", "Priority"],
    )
    assert not model.usage()["loaded"]


def test_batch_defers_nonmatches_only_after_a_verified_edit():
    model = OnDemand()
    router = Router("reuse", model, prefer_unseen=True)
    data = json.loads(Path("example-sections.json").read_bytes())
    data["sections"].pop("Guests")
    for row in data["records"].values():
        row.pop("Occupants")
    result = rehearse(json.dumps(data).encode(), router, once)
    assert result["released"]
    assert [r["route"] for r in result["receipts"]] == ["exact", "memory", "unseen"]
    assert result["receipts"][-1]["trace"][1] == "Opened Billing → Rate"
    assert result["summary"]["actions"] == 26
    assert result["summary"]["row_changes"] == 3
    assert not model.usage()["loaded"]


@pytest.fixture
def evidence():
    return json.loads(Path("evidence/ordering.json").read_bytes())


def test_evidence_checks_disjoint_pairs_and_effects(evidence):
    groups = summarize(evidence)
    assert len(groups) == 12
    assert savings(groups, "index") == (28, -42)
    assert savings(groups, "reuse") == (26, -18)
    assert chart(groups) == Path("evidence/ordering.svg").read_text().strip()
    for (variant, mode, prefer), totals in groups.items():
        assert totals["verified"] == totals["updates"] == (0 if variant == "stale" else 12)
        assert totals["held"] == (12 if variant == "stale" else 0)
        assert totals["calls"] == (0 if mode == "index" else 8 if prefer else 12)


@pytest.mark.parametrize(
    ("error", "message"),
    [
        ("duplicate", "Missing or duplicate run"),
        ("actions", "Action count"),
        ("trace", "Unexpected inspection order"),
        ("updates", "Unexpected decision or write"),
        ("tokens", "Token count"),
        ("digit", "Invalid digit"),
    ],
)
def test_reject_inconsistent_evidence(evidence, error, message):
    rows = evidence["runs"]
    row = next(r for r in rows if r["calls"] and r["prefer_unseen"])
    if error == "duplicate":
        rows[-1] = rows[0]
    elif error == "actions":
        row["actions"] -= 2
    elif error == "trace":
        row["trace"].pop(1)
    elif error == "updates":
        row["mutation_count"] += 1
    elif error == "tokens":
        row["calls"][0]["total_tokens"] -= 1
    else:
        row["calls"][0]["choice"] = "4"
    with pytest.raises(ValueError, match=message):
        summarize(evidence)
