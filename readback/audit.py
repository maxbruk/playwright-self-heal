"""Check the public evidence for gaps or contradictory claims without loading GTK or a model."""

import json
from collections import Counter
from pathlib import Path

MODES = ("exact", "scan", "index", "always", "reuse")


def ensure(condition: bool, reason: str) -> None:
    if not condition:
        raise ValueError(reason)


def audit(bundle: dict) -> list[str]:
    lines = []
    cases = {case["key"]: case for case in bundle["cases"]}
    rows = bundle["runs"]
    ensure(len(cases) == len(bundle["cases"]) == 41, "Expected 41 unique cases")
    ensure(
        Counter((r["mode"], r["case"]) for r in rows)
        == Counter((mode, key) for mode in MODES for key in cases),
        "Missing or duplicate results",
    )
    for mode in MODES:
        group = [r for r in rows if r["mode"] == mode]
        outcomes = Counter(r["outcome"] for r in group)
        for r in group:
            key = r["case"]
            g = cases[key]["goal"]
            expected = [[g["record"], g["field"], g["after"]]]
            ensure(r["outcome"] in ("completed", "held", "unconfirmed"), f"{key} wrong write")
            ensure(0 <= r["attempts"] <= 1, "More than one Save")
            ensure(len(r["calls"]) == int(r["route"] == "model"), "Inference count mismatch")
            if r["calls"]:
                call = r["calls"][0]
                ensure(
                    mode in ("always", "reuse") and call["completion_tokens"] == 1, "Token budget"
                )
                ensure(call["total_tokens"] == call["prompt_tokens"] + 1, "Missing prompt tokens")
            if r["outcome"] == "held":
                ensure(not r["writes"] and not r["attempts"] and r["state"] == "deferred", key)
            else:
                ensure(r["writes"] == expected and r["attempts"] == 1, f"{key} unexpected Save")
                if r["outcome"] == "completed":
                    ensure(
                        r["state"] == "verified"
                        and r["trace"][-1] == "Reopened and checked stored value",
                        key,
                    )
                else:
                    ensure(r["state"] == "uncertain" and cases[key]["fault"] == "dropped save", key)
        actions = sum(r["actions"] for r in group)
        calls = sum(len(r["calls"]) for r in group)
        tokens = sum(c["total_tokens"] for r in group for c in r["calls"])
        seconds = sum(r["elapsed_ms"] for r in group) / 1000
        lines.append(
            f"{mode} {outcomes['completed']} completed, {outcomes['held']} held, "
            f"{outcomes['unconfirmed']} unconfirmed, {actions} actions, {calls} calls, "
            f"{tokens} tokens, {seconds:.1f}s"
        )
    return lines


if __name__ == "__main__":
    for summary in audit(json.loads(Path("evidence/results.json").read_text())):
        print(summary)
