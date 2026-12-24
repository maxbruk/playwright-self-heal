"""Replay the recorded actions against the real Tk app without loading a model."""

import base64
import hashlib
import json
import time

from .contract import ENTRANTS, MAX_ACTIONS, check_episode
from .tasks import TASKS

MAX_BYTES = 256 * 1024


def read_traces(stream):
    raw = stream.read(MAX_BYTES + 1)
    if len(raw) > MAX_BYTES:
        raise ValueError("Desktop evidence too large")
    runs = json.loads(raw)
    if set(runs) != set(ENTRANTS):
        raise ValueError("Missing or unexpected entrant")
    for model, run in runs.items():
        if run["id"] != model or set(run["episodes"]) != set(TASKS):
            raise ValueError(f"Unexpected desktop coverage for {model}")
        for task, episode in run["episodes"].items():
            check_episode(model, task, episode)
    return runs


def check_frame(png, expected, where):
    data = base64.b64decode(png, validate=True)
    name = hashlib.sha256(data).hexdigest()[:18] + ".png"
    if name != expected:
        raise ValueError(f"{where}: expected {expected}, observed {name}")


def replay_episode(app, episode, label):
    for i, step in enumerate(episode["trace"], 1):
        if app.committed is not None:
            raise ValueError(f"{label}: unexpected action after Save")
        check_frame(app.observe(), step["frame"], f"{label} before action {i}")
        # Compressing a pause can turn two independent clicks into a double
        # click and select text. Preserve a bounded gap on the focused entry.
        if step["action"]["verb"] == "click" and app.entry and app.root.focus_get() == app.entry:
            time.sleep(min(step["inference_ms"], 1000) / 1000)
        app.act(step["action"])
    check_frame(app.observe(), episode["final"], f"{label} final screen")
    actual = list(app.committed) if app.committed is not None else None
    if actual != episode["saved"]:
        raise ValueError(f"{label}: saved record mismatch")
    if actual is None:
        # An early stop leaves no rejected model response to replay.
        return "budget_exhausted" if len(episode["trace"]) == MAX_ACTIONS else "early_stop"
    if app.verdict() != episode["verdict"]:
        raise ValueError(f"{label}: application verdict mismatch")
    return "completed" if app.verdict() == "completed" else "wrong_save"


def verify(stream):
    from .desktop import Desk
    from .guest import private_display

    runs = read_traces(stream)
    summary = {}
    with private_display():
        for model in ENTRANTS:
            counts = dict.fromkeys(("completed", "wrong_save", "budget_exhausted", "early_stop"), 0)
            counts["actions"] = 0
            for task in TASKS:
                episode = runs[model]["episodes"][task]
                app = Desk(task)
                try:
                    outcome = replay_episode(app, episode, f"{model} / {task}")
                finally:
                    app.root.destroy()
                counts[outcome] += 1
                counts["actions"] += len(episode["trace"])
            summary[model] = counts
    episodes = len(TASKS) * len(ENTRANTS)
    actions = sum(item["actions"] for item in summary.values())
    return {
        "episodes": episodes,
        "actions": actions,
        "matched_frames": actions + episodes,
        "systems": summary,
    }
