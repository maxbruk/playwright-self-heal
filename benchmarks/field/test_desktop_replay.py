"""Check the archived evidence and the replay boundary without starting a display."""

import base64
import hashlib
import json
from io import BytesIO
from pathlib import Path
from unittest.mock import Mock

import pytest

from .contract import check_episode
from .tasks import TASKS
from .verify_desktop import MAX_BYTES, read_traces, replay_episode

ARCHIVE = Path(__file__).parent / "data" / "desktop.json"


@pytest.fixture
def runs():
    return read_traces(BytesIO(ARCHIVE.read_bytes()))


def test_corpus_includes_failures_and_stops(runs):
    assert runs["rules"]["episodes"]["D05"]["verdict"] == "no match"
    assert runs["gemma"]["episodes"]["D03"]["verdict"] == "invalid action"
    assert runs["gemma"]["episodes"]["D02"]["verdict"] == "unfinished"
    mistake = runs["inkling"]["episodes"]["D03"]
    assert mistake["verdict"] == "wrong value"
    assert mistake["saved"] == ["Inventory", "Cobalt", "Units", "10"]


def test_bound_input_before_parsing():
    with pytest.raises(ValueError, match="too large"):
        read_traces(BytesIO(b" " * (MAX_BYTES + 1)))


@pytest.mark.parametrize("missing", ["system", "task", "identity"])
def test_require_a_complete_comparison(runs, missing):
    if missing == "system":
        del runs["rules"]
    elif missing == "task":
        del runs["inkling"]["episodes"]["D07"]
    else:
        runs["gemma"]["id"] = "qwen"
    with pytest.raises(ValueError, match=r"entrant|coverage"):
        read_traces(BytesIO(json.dumps(runs).encode()))


@pytest.mark.parametrize(
    ("change", "message"),
    [
        ("empty", "Save requires"),
        ("type_only", "Save requires"),
        ("missing_save", "Inconsistent verdict"),
        ("short_save", "Malformed saved record"),
        ("bad_click", "Unexpected action"),
        ("extra", "Invalid action count"),
        ("frame", "Invalid frame reference"),
        ("tokens", "Invalid model usage"),
        ("latency", "Invalid action duration"),
        ("wall", "Invalid episode duration"),
    ],
)
def test_reject_impossible_completion(runs, change, message):
    episode = runs["qwen"]["episodes"]["D03"]
    trace = episode["trace"]
    if change == "empty":
        trace.clear()
    elif change == "type_only":
        trace.pop()
        assert trace[-1]["action"]["verb"] == "type"
    elif change == "missing_save":
        episode["saved"] = None
    elif change == "short_save":
        episode["saved"].pop()
    elif change == "bad_click":
        trace[0]["action"]["x"] = True
    elif change == "extra":
        trace.extend(trace)
    elif change == "frame":
        episode["final"] = "frame.png"
    elif change == "tokens":
        trace[0]["input"] = 0
    elif change == "latency":
        trace[0]["inference_ms"] = float("nan")
    else:
        episode["wall_ms"] = -1
    with pytest.raises(ValueError, match=message):
        check_episode("qwen", "D03", episode)


@pytest.mark.parametrize(
    ("system", "task", "reason"),
    [
        ("rules", "D05", "unfinished"),
        ("gemma", "D03", "no match"),
        ("gemma", "D02", "invalid action"),
    ],
)
def test_stop_reason_depends_on_policy_and_budget(runs, system, task, reason):
    episode = runs[system]["episodes"][task]
    episode["verdict"] = reason
    with pytest.raises(ValueError, match="Inconsistent verdict"):
        check_episode(system, task, episode)


def frame(data):
    return hashlib.sha256(data).hexdigest()[:18] + ".png"


@pytest.fixture
def one_click():
    app = Mock(entry=None, committed=None)
    app.observe.side_effect = [base64.b64encode(data) for data in (b"before", b"after")]
    app.verdict.return_value = "completed"
    app.act.side_effect = lambda _: setattr(app, "committed", TASKS["D01"])
    action = {"verb": "click", "x": 800, "y": 800, "text": ""}
    episode = {
        "trace": [{"frame": frame(b"before"), "action": action}],
        "final": frame(b"after"),
        "saved": list(TASKS["D01"]),
        "verdict": "completed",
    }
    return app, episode


def test_unexpected_screen_prevents_dispatch(one_click):
    app, episode = one_click
    episode["trace"][0]["frame"] = frame(b"unseen")
    with pytest.raises(ValueError, match="before action 1"):
        replay_episode(app, episode, "test")
    app.act.assert_not_called()


def test_save_ends_the_episode(one_click):
    app, episode = one_click
    episode["trace"] *= 2
    with pytest.raises(ValueError, match="after Save"):
        replay_episode(app, episode, "test")
    app.act.assert_called_once()


@pytest.mark.parametrize("failure", ["final screen", "saved record", "application verdict"])
def test_pixels_and_state_are_separate_checks(one_click, failure):
    app, episode = one_click
    if failure == "final screen":
        episode["final"] = frame(b"unseen")
    elif failure == "saved record":
        episode["saved"] = list(TASKS["D02"])
    else:
        app.verdict.return_value = "wrong value"
    with pytest.raises(ValueError, match=failure):
        replay_episode(app, episode, "test")
    app.act.assert_called_once()
