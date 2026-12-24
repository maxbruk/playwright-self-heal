import json
from copy import deepcopy
from dataclasses import replace
from pathlib import Path
from unittest.mock import Mock

import pytest

from agent.controller import Router
from lab.batch import Preflight, output, parse, rehearse, screen_input, stop_reason
from lab.run import once


def test_batch_reuses_a_verified_path():
    data = Path("example.json").read_bytes()
    router = Router("index")
    result = rehearse(data, router, once)
    assert result["released"]
    assert result["records"]["COBALT-18"] == {
        "Price": "25",
        "Quantity": "37",
        "Destination": "Rome",
    }
    assert result["records"]["COBALT-81"]["Quantity"] == "21"
    assert result["receipts"][1]["route"] == "memory"
    assert router.learned
    compact = output(result, summary_only=True)
    assert set(compact) == {"released", "summary"}
    assert compact["summary"]["status"] == "released"
    assert compact["summary"]["verified"] == 2
    assert compact["summary"]["not_run"] == []
    assert compact["summary"]["stopped_at"] is None
    assert compact["summary"]["save_attempts"] == compact["summary"]["row_changes"] == 2
    assert "COBALT" not in json.dumps(compact)


def test_conflict_withholds_the_entire_result():
    data = json.loads(Path("example.json").read_bytes())
    data["edits"].append({"record": "COBALT-18", "field": "Price", "before": "25", "after": "29"})
    raw = json.dumps(data).encode()
    assert screen_input(raw, ["--check"])["ready"]

    def concurrent_change(case, router, records):
        if case.key == "edit-2":
            records = deepcopy(records)
            records["COBALT-81"]["Quantity"] = "14"
        return once(case, router, records=records)

    existing = {("Other", ("Elsewhere",)): "Elsewhere"}
    router = Router("index", learned=existing.copy())
    result = rehearse(raw, router, concurrent_change)
    assert router.learned == existing
    assert not result["released"]
    assert "records" not in result
    assert [r["outcome"] for r in result["receipts"]] == ["completed", "held"]
    assert result["receipts"][1]["route"] == "memory"
    summary = result["summary"]
    assert summary["status"] == "held"
    assert summary["requested"] == 3
    assert summary["stopped_at"] == 2
    assert summary["verified"] == summary["save_attempts"] == summary["row_changes"] == 1
    assert summary["not_run"] == [3]
    assert summary["stale_edits"] == []
    assert "COBALT" not in json.dumps(output(result, summary_only=True))


def test_stale_inputs_and_already_applied_values_cost_no_inference_or_actions():
    data = Path("example-stale.json").read_bytes()
    planner = Mock(side_effect=AssertionError("Planner called"))
    execute = Mock(side_effect=AssertionError("Desktop started"))
    result = rehearse(data, Router("reuse", planner), execute)
    planner.assert_not_called()
    execute.assert_not_called()
    assert screen_input(data, []) == result
    assert screen_input(data, ["--check"]) == {
        "requested": 3,
        "stale_edits": [2, 3],
        "ready": False,
    }
    assert result == {
        "released": False,
        "receipts": [],
        "summary": {
            "requested": 3,
            "verified": 0,
            "status": "stale_input",
            "stale_edits": [2, 3],
            "stopped_at": None,
            "not_run": [1, 2, 3],
            "actions": 0,
            "row_changes": 0,
            "save_attempts": 0,
        },
    }
    compact = screen_input(data, ["--summary", "--qwen"])
    assert set(compact) == {"released", "summary", "model"}
    assert not compact["model"]["loaded"]
    assert compact["model"]["calls"] == compact["model"]["tokens"] == 0


@pytest.mark.parametrize(
    ("fault", "reason", "changes"),
    [("dropped save", "unconfirmed", 0), ("restored neighbor", "effect_mismatch", 3)],
)
def test_compact_receipt_distinguishes_after_save_failures(fault, reason, changes):
    def faulty(case, router, records):
        return once(replace(case, fault=fault), router, records=records)

    result = rehearse(Path("example.json").read_bytes(), Router("index"), faulty)
    compact = output(result, summary_only=True)
    assert compact["summary"]["status"] == reason
    assert compact["summary"]["verified"] == 0
    assert compact["summary"]["save_attempts"] == 1
    assert compact["summary"]["row_changes"] == changes
    assert compact["summary"]["stopped_at"] == 1
    assert compact["summary"]["not_run"] == [2]
    assert not compact["released"]
    assert "COBALT" not in json.dumps(compact)


def test_failure_classification_preserves_conflicts_and_ambiguous_dispatch():
    assert stop_reason({"state": "conflict", "outcome": "unconfirmed", "attempts": 1}) == "conflict"
    assert stop_reason({"state": "uncertain", "outcome": "held", "attempts": 1}) == "unconfirmed"


def test_partial_or_stale_batch_cannot_claim_release():
    with pytest.raises(ValueError, match="fully verified"):
        Preflight(2, ()).finish([], {"one": {}})
    with pytest.raises(ValueError, match="fully verified"):
        Preflight(2, (1,)).finish([], {"two": {}})


@pytest.mark.parametrize(
    "flags", [[], ["--qwen"], ["--summary"], ["--qwen", "--summary"], ["--summary", "--qwen"]]
)
def test_execution_flags_preserve_live_validation(flags):
    assert screen_input(Path("example.json").read_bytes(), flags) is None


@pytest.mark.parametrize(
    "flags",
    [["--check", "--summary"], ["--check", "--qwen"], ["--other"], ["--summary", "--summary"]],
)
def test_invalid_flags(flags):
    with pytest.raises(ValueError, match="Expected batch"):
        screen_input(Path("example.json").read_bytes(), flags)


def test_all_target_positions_are_checked_without_disclosing_literals():
    fields = ["Kind", "Code", "Store", "Amount"]
    records = {f"Private-{i}": dict.fromkeys(fields, "Initial") for i in range(4)}
    edits = [
        {"record": key, "field": field, "before": "Initial", "after": "Next"}
        for key in records
        for field in fields
    ]
    data = {"sections": {f: f for f in fields}, "records": records, "edits": edits}
    for n, edit in enumerate(edits, 1):
        edit["before"] = "Unexpected"
        reply = screen_input(json.dumps(data).encode(), ["--check"])
        assert reply == {"ready": False, "requested": 16, "stale_edits": [n]}
        edit["before"] = "Initial"
    assert screen_input(json.dumps(data).encode(), ["--check"]) == {
        "ready": True,
        "requested": 16,
        "stale_edits": [],
    }


def test_stale_input_never_hides_a_later_schema_error():
    data = json.loads(Path("example-stale.json").read_bytes())
    data["edits"].append(data["edits"][0])
    with pytest.raises(ValueError, match="Duplicate target"):
        screen_input(json.dumps(data).encode(), ["--check"])


@pytest.mark.parametrize("bad", [b"{}", b'{"a": 1,"a": 2}', b"x" * 65537, b'{"records":[]}'])
def test_input_rejected_before_starting_desktop(bad):
    with pytest.raises(ValueError, match=r"Expected|Repeated|large"):
        parse(bad)
