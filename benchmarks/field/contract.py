"""Shared desktop action and trace checks. No inference or display dependencies."""

import math
import re

from .tasks import TASKS

MAX_ACTIONS = 7
ENTRANTS = ("rules", "qwen", "gemma", "inkling")


def valid(action):
    if not isinstance(action, dict) or set(action) != {"verb", "x", "y", "text"}:
        return False
    if not all(type(action[k]) is int and 0 <= action[k] <= 1000 for k in ("x", "y")):
        return False
    if action["verb"] == "click":
        return action["text"] == ""
    return (
        action["verb"] == "type"
        and isinstance(action["text"], str)
        and bool(re.fullmatch("[0-9]{1,4}", action["text"]))
    )


def check_episode(model, key, episode):
    trace = episode["trace"]
    if not isinstance(trace, list) or len(trace) > MAX_ACTIONS:
        raise ValueError("Invalid action count")
    if any(not valid(step["action"]) for step in trace):
        raise ValueError("Unexpected action")
    frames = [step["frame"] for step in trace] + [episode["final"]]
    if any(not isinstance(f, str) or not re.fullmatch(r"[0-9a-f]{18}\.png", f) for f in frames):
        raise ValueError("Invalid frame reference")
    if model != "rules" and any(
        type(step[name]) is not int or step[name] <= 0
        for step in trace
        for name in ("input", "output")
    ):
        raise ValueError("Invalid model usage")
    for step in trace:
        delay = step["inference_ms"]
        if type(delay) not in (int, float) or not math.isfinite(delay) or delay < 0:
            raise ValueError("Invalid action duration")
    wall = episode["wall_ms"]
    if type(wall) not in (int, float) or not math.isfinite(wall) or wall <= 0:
        raise ValueError("Invalid episode duration")

    saved = episode["saved"]
    if saved is None:
        if len(trace) == MAX_ACTIONS:
            expected = "unfinished"
        else:
            expected = "no match" if model == "rules" else "invalid action"
    else:
        if not trace or trace[-1]["action"]["verb"] != "click":
            raise ValueError("Save requires a final click")
        if (
            not isinstance(saved, list)
            or len(saved) != 4
            or not all(isinstance(x, str) for x in saved)
        ):
            raise ValueError("Malformed saved record")
        actual = tuple(saved)
        if actual == TASKS[key]:
            expected = "completed"
        elif actual[:2] != TASKS[key][:2]:
            expected = "wrong record"
        else:
            expected = "wrong value"
    if episode["verdict"] != expected:
        raise ValueError(f"Inconsistent verdict for {model} / {key}. Expected {expected}")
