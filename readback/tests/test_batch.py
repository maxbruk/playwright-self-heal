import json
from pathlib import Path

import pytest

from agent.controller import Router
from lab.batch import parse, rehearse
from lab.run import once


def test_batch_reuses_a_verified_path():
    data = Path("example.json").read_bytes()
    result = rehearse(data, Router("index"), once)
    assert result["released"]
    assert result["records"]["COBALT-18"] == {
        "Price": "25",
        "Quantity": "37",
        "Destination": "Rome",
    }
    assert result["records"]["COBALT-81"]["Quantity"] == "21"
    assert result["receipts"][1]["route"] == "memory"


def test_conflict_withholds_the_entire_result():
    data = json.loads(Path("example.json").read_bytes())
    data["edits"][1]["before"] = "14"
    result = rehearse(json.dumps(data).encode(), Router("index"), once)
    assert not result["released"]
    assert "records" not in result
    assert [r["outcome"] for r in result["receipts"]] == ["completed", "held"]


@pytest.mark.parametrize("bad", [b"{}", b'{"a": 1,"a": 2}', b"x" * 65537, b'{"records":[]}'])
def test_input_rejected_before_starting_desktop(bad):
    with pytest.raises(ValueError, match=r"Expected|Repeated|large"):
        parse(bad)
