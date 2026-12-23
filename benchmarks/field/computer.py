"""Bounded screenshot-only episodes. Only the Linux process can dispatch input."""

from __future__ import annotations

import base64
import hashlib
import json
import re
import time

from .capture import digest
from .tasks import TASKS, goal
from .vm import guest

INSTRUCTIONS = """You operate one desktop application using its screenshot. Choose just the next action.
Click the center of a visible control using integer coordinates normalized from 0 to 1000 on each axis.
Top left is (0,0), bottom right (1000,1000). For a click set text to the empty string.
To change a number first click the number field, then type the digits. Type automatically replaces all selected field contents. For type set x and y to zero.
Verify the requested record and value before clicking Save. Save ends the task. The task allows seven actions."""
FORMAT = {
    "type": "json_schema",
    "json_schema": {
        "name": "input_event",
        "strict": True,
        "schema": {
            "type": "object",
            "properties": {
                "verb": {"type": "string", "enum": ["click", "type"]},
                "x": {"type": "integer", "minimum": 0, "maximum": 1000},
                "y": {"type": "integer", "minimum": 0, "maximum": 1000},
                "text": {"type": "string"},
            },
            "required": ["verb", "x", "y", "text"],
            "additionalProperties": False,
        },
    },
}
SETTINGS = {
    "temperature": 0,
    "max_tokens": 1536,
    "reasoning_effort": "none",
    "response_format": FORMAT,
}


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


def vision(client, alias, png, task, history):
    prompt = task + "\nActions so far: " + json.dumps(history)
    response = client.post(
        "/v1/chat/completions",
        json={
            "model": alias,
            "messages": [
                {"role": "system", "content": INSTRUCTIONS},
                {
                    "role": "user",
                    "content": [
                        {"type": "text", "text": prompt},
                        {"type": "image_url", "image_url": {"url": "data:image/png;base64," + png}},
                    ],
                },
            ],
            **SETTINGS,
        },
    )
    response.raise_for_status()
    result = response.json()
    if result.get("model") != alias:
        raise ValueError("Server returned a different model")
    choice = result["choices"][0]
    tokens = {
        "input": result["usage"]["prompt_tokens"],
        "output": result["usage"]["completion_tokens"],
    }
    if min(tokens.values()) <= 0:
        raise ValueError("Missing model usage")
    try:
        action = (
            json.loads(choice["message"]["content"]) if choice["finish_reason"] == "stop" else None
        )
    except (ValueError, TypeError):
        action = None
    return action, tokens


def ocr_policy(task, words, history):
    """Exact text matching on Tesseract boxes. Uses the task grammar, no fixed coordinates."""
    section, name, value = re.fullmatch(
        r"Open (\w+), select (\w+), set \w+ to (\w+) and click Save\. Keep all other records unchanged\.",
        task,
    ).groups()
    steps = [section, name, value, "Save"]
    if value.isdigit():
        steps = [section, name, "number", "type", "Save"]
    if len(history) >= len(steps):
        return None
    step = steps[len(history)].lower()
    if step == "type":
        return {"verb": "type", "x": 0, "y": 0, "text": value}
    if step == "number":
        step = next((word for word in words if word.isdigit()), "")
    if step not in words:
        return None
    x, y = words[step]
    return {"verb": "click", "x": x, "y": y, "text": ""}


def frame(png, folder):
    data = base64.b64decode(png, validate=True)
    if not data.startswith(b"\x89PNG\r\n\x1a\n"):
        raise ValueError("Missing guest screenshot")
    name = hashlib.sha256(data).hexdigest()[:18] + ".png"
    path = folder / name
    if not path.exists():
        path.write_bytes(data)
    return name


def run_desktop(model, client, target):
    from .basalt import PACKS

    folder = target / "frames"
    folder.mkdir(exist_ok=True)
    use_ocr = model == "rules"
    episodes = {}
    with guest("desktop") as request:
        for task in TASKS:
            history = []
            trace = []
            start = time.perf_counter()
            state = request({"task": task, "ocr": use_ocr})
            while "verdict" not in state:
                shot = frame(state["png"], folder)
                begin = time.perf_counter()
                if use_ocr:
                    action = ocr_policy(goal(task), state["words"], history)
                    tokens = {}
                else:
                    action, tokens = vision(
                        client, PACKS[model]["alias"], state["png"], goal(task), history
                    )
                if not valid(action):
                    state["verdict"] = "no match" if use_ocr else "invalid action"
                    break
                trace.append(
                    {
                        "frame": shot,
                        "action": action,
                        "inference_ms": round(1000 * (time.perf_counter() - begin), 2),
                        **tokens,
                    }
                )
                history.append(action)
                state = request({"action": action, "ocr": use_ocr})
            episodes[task] = {
                "trace": trace,
                "final": frame(state["png"], folder),
                "verdict": state["verdict"],
                "saved": state.get("saved"),
                "wall_ms": round(1000 * (time.perf_counter() - start), 2),
            }
            print(task, state["verdict"], len(trace), flush=True)
    return {
        "id": model,
        "episodes": episodes,
        "tasks": digest(TASKS),
        "prompt": digest([INSTRUCTIONS, SETTINGS]),
    }
