"""Fast regression checks on the scorecard, independent of Basalt or a GPU."""

import json

import httpx
import pytest

from .capture import load
from .computer import valid
from .inference import WARMUP, predict
from .render import export
from .score import assess, report, validate
from .targets import BUTTON


def test_action_choice_does_not_prove_repair():
    label = {"decision": "repair", "expected": "Two seats held"}
    proposal = {"decision": "repair", "selector": "#other"}
    result = assess(label, proposal, {"#other": "One seat held"})
    assert result["correct"]
    assert not result["passed"]
    assert result["outcome"] == "bad repair"


def test_checked_in_results_are_traceable():
    d = report()
    assert d["totals"] == {"repair": 16, "wait": 8, "report": 24}
    for model in d["models"].values():
        assert model["repaired"] <= min(model["attempted"], 16)
        assert model["ok"] <= model["triage"]
        assert model["ok"] == sum(x["passed"] for x in model["rows"].values())
    export(check=True)


@pytest.mark.parametrize("change", ["dataset", "alias", "fallback", "partial"])
def test_reject_mixed_or_partial_runs(change):
    runs = load("runs.json")
    q = runs["qwen"]
    rows = q["passes"][0]["rows"]
    if change == "dataset":
        rows["B01"]["evidence"] = "another-case"
    elif change == "alias":
        q["pack"] = "other"
    elif change == "fallback":
        rows["B01"]["output"] = 0
    else:
        del rows["B01"]
    with pytest.raises(ValueError, match=r"observation|configuration|usage|case"):
        validate(runs, load("observations.json"))


def test_model_sees_no_oracle_and_cannot_substitute_a_different_alias():
    def reply(request):
        sent = json.loads(request.content)
        assert json.loads(sent["messages"][1]["content"]) == WARMUP
        return httpx.Response(200, json={"model": "unexpected"})

    with (
        httpx.Client(transport=httpx.MockTransport(reply), base_url="http://127.0.0.1") as client,
        pytest.raises(ValueError, match="Different model"),
    ):
        predict(client, "test", WARMUP)


@pytest.mark.parametrize(
    "selector", ["button", "a,button", "#go >> a", "#two words", "*", "[data-test]"]
)
def test_only_one_button_id_is_accepted(selector):
    assert not BUTTON.fullmatch(selector)


def test_no_commands_or_unbounded_input():
    click = {"verb": "click", "x": 102, "y": 315, "text": ""}
    assert valid(click)
    assert not valid(click | {"x": True})
    assert not valid(click | {"y": 1001})
    assert not valid(click | {"verb": "shell"})
    assert not valid(click | {"verb": "type", "text": "hello"})
    assert not valid(click | {"verb": "type", "text": "12345"})
    assert not valid(click | {"extra": "unexpected"})
    assert valid(click | {"verb": "type", "text": "35"})
