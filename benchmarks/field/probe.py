"""Exercise hit testing, state grading and guest Chromium before a model run."""

import base64
import sys
from pathlib import Path

from .scenarios import suite
from .vm import guest


def click(x, y):
    return {"verb": "click", "x": round(x * 1000 / 799), "y": round(y * 1000 / 499), "text": ""}


def check(out):
    with guest("desktop") as request:
        for task, actions, expected in [
            (
                "D03",
                [
                    click(400, 110),
                    click(120, 410),
                    click(475, 280),
                    {"verb": "type", "x": 0, "y": 0, "text": "37"},
                    click(600, 400),
                ],
                "completed",
            ),
            (
                "D01",
                [click(125, 110), click(120, 210), click(500, 280), click(600, 400)],
                "wrong record",
            ),
            ("D02", [click(650, 110), click(110, 410), click(600, 400)], "wrong value"),
        ]:
            state = request({"task": task, "ocr": True})
            print(list(state["words"]))
            for i, action in enumerate(actions):
                state = request({"action": action, "ocr": True})
                if task == "D03":
                    (out / f"check-{i}.png").write_bytes(base64.b64decode(state["png"]))
                    print(list(state["words"]))
            print(task, state.get("saved"), state.get("verdict"))
            assert state.get("verdict") == expected
    with guest("replay") as request:
        positive = next(c for c in suite() if c.kind == "lookalike")
        answer = positive.state()["target"]
        results = request({positive.key: [answer, "#secondary", "button"]})
        print(results)
        row = results["results"][positive.key]
        assert row[answer] == positive.flow.success
        assert row["button"] == "invalid selector"
        assert row["#secondary"] != positive.flow.success


if __name__ == "__main__":
    check(Path(sys.argv[1]))
