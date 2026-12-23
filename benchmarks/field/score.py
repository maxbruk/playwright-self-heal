"""Score the frozen first pass. Replicates only measure agreement and operating cost."""

from __future__ import annotations

import argparse
import json
import math
from collections import Counter
from pathlib import Path
from statistics import median

from .basalt import OPTIONS, PACKS
from .capture import DATA, digest, encode, load
from .computer import INSTRUCTIONS, SETTINGS, valid
from .inference import CONFIG, PROMPT
from .scenarios import TRUTH, suite
from .tasks import TASKS, goal
from .vm import guest

IDS = ("rules", "qwen", "gemma", "inkling")
NAMES = {m: p["name"] for m, p in PACKS.items()} | {"rules": "Rules"}
KINDS = {
    "rename": "Renamed control",
    "lookalike": "Lookalike",
    "pending": "Pending",
    "unavailable": "Service outage",
    "missing": "Missing action",
    "incorrect": "Wrong result",
}


def ensure(condition, msg):
    if not condition:
        raise ValueError(msg)


def load_runs(source: Path, desktop=False):
    files = {}
    for m in IDS:
        file = source / (m + ("-desktop" if desktop else "") + ".json")
        files[m] = json.loads(file.read_bytes())
    return files


def validate(runs, obs):
    ensure(set(runs) == set(IDS), "Incomplete entrants")
    for model, run in runs.items():
        ensure(run["id"] == model and run["dataset"] == digest(obs), "Evidence changed")
        ensure(run["prompt"] == digest([PROMPT, CONFIG]), "Prompt changed")
        if model != "rules":
            ensure(
                run["pack"] == PACKS[model]["sha"] and run["options"] == OPTIONS,
                "Unexpected model configuration",
            )
        ensure([p["seed"] for p in run["passes"]] == [713, 920], "Wrong replicate order")
        for trial in run["passes"]:
            ensure(set(trial["rows"]) == set(obs), "Missing case")
            if model != "rules":
                ensure(trial["gpu_mj"] > 0, "Missing energy data")
            for key, row in trial["rows"].items():
                ensure(row["evidence"] == digest(obs[key]) and row["ms"] > 0, "Invalid observation")
                ensure(
                    row["decision"] in {"report", "repair", "wait", "invalid"}, "Unknown decision"
                )
                if model != "rules":
                    ensure(
                        row["input"] > 0 and row["output"] > 0 and "category" not in row,
                        "Missing model usage",
                    )


def proposals(runs):
    values = {}
    for run in runs.values():
        for trial in run["passes"]:
            for key, row in trial["rows"].items():
                if row["decision"] == "repair":
                    values.setdefault(key, set()).add(row["selector"])
    return {k: sorted(v) for k, v in sorted(values.items())}


def assess(label, row, outcomes):
    pred = row["decision"]
    truth = label["decision"]
    correct = truth == pred
    result = outcomes[row["selector"]] if pred == "repair" else None
    passed = correct and (pred != "repair" or result == label["expected"])
    if passed:
        outcome = "verified" if pred == "repair" else "correct"
    elif pred == "invalid":
        outcome = "invalid"
    elif truth == "report":
        outcome = "missed defect"
    elif pred == "report":
        outcome = "false alarm"
    elif pred == "repair":
        outcome = "bad repair"
    else:
        outcome = "missed repair"
    return {
        "decision": pred,
        "selector": row["selector"],
        "result": result,
        "correct": correct,
        "passed": passed,
        "outcome": outcome,
    }


def summarize(runs, labels, observations, replays):
    validate(runs, observations)
    ensure(set(labels) == set(observations) == {c.key for c in suite()}, "Wrong coverage")
    for case in suite():
        label = labels[case.key]
        ensure(
            label["kind"] == case.kind
            and label["decision"] == TRUTH[case.kind]
            and label["expected"] == case.flow.success,
            "Key mismatch",
        )
    expected = proposals(runs)
    outcomes = replays["results"]
    ensure({k: sorted(v) for k, v in outcomes.items()} == expected, "Replay coverage mismatch")
    cards = {}
    for m in IDS:
        first, second = runs[m]["passes"]
        rows = {}
        for key in labels:
            a, b = first["rows"][key], second["rows"][key]
            rows[key] = assess(labels[key], a, outcomes.get(key, {}))
            rows[key]["same"] = (a["decision"], a["selector"]) == (b["decision"], b["selector"])
        trials = [r for p in (first, second) for r in p["rows"].values()]
        times = sorted(t["ms"] for t in trials)
        cards[m] = {
            "title": NAMES[m],
            "rows": rows,
            "ok": sum(r["passed"] for r in rows.values()),
            "triage": sum(r["correct"] for r in rows.values()),
            "stable": sum(r["same"] for r in rows.values()),
            "miss": sum(
                labels[k]["decision"] == "report" and r["decision"] != "report"
                for k, r in rows.items()
            ),
            "alarm": sum(
                labels[k]["decision"] != "report" and r["decision"] == "report"
                for k, r in rows.items()
            ),
            "repaired": sum(r["outcome"] == "verified" for r in rows.values()),
            "attempted": sum(r["decision"] == "repair" for r in rows.values()),
            "invalid": sum(r["decision"] == "invalid" for r in rows.values()),
            "p50": round(median(times), 2),
            "p95": round(times[math.ceil(0.95 * len(times)) - 1], 2),
            "input": sum(t.get("input", 0) for t in trials),
            "output": sum(t.get("output", 0) for t in trials),
            "wh": round((first["gpu_mj"] + second["gpu_mj"]) / 3_600_000, 4)
            if m != "rules"
            else None,
        }
    return cards


def desktop_scores(runs):
    ensure(set(runs) == set(IDS), "Desktop entrants missing")
    summary = {}
    for m, run in runs.items():
        ensure(
            run["id"] == m
            and run["tasks"] == digest(TASKS)
            and run["prompt"] == digest([INSTRUCTIONS, SETTINGS]),
            "Mismatched desktop task",
        )
        if m != "rules":
            ensure(run["pack"] == PACKS[m]["sha"] and run["options"] == OPTIONS, "Wrong pack")
        episodes = run["episodes"]
        ensure(set(episodes) == set(TASKS), "Missing desktop task")
        for k, e in episodes.items():
            ensure(
                len(e["trace"]) <= 7 and all(valid(s["action"]) for s in e["trace"]),
                "Unexpected action",
            )
            if m != "rules":
                ensure(
                    all(s["input"] > 0 and s["output"] > 0 for s in e["trace"]),
                    "Invalid model usage",
                )
            if e["saved"]:
                saved = tuple(e["saved"])
                expected = (
                    "completed"
                    if saved == TASKS[k]
                    else "wrong record"
                    if saved[:2] != TASKS[k][:2]
                    else "wrong value"
                )
                ensure(e["verdict"] == expected, "Incorrect saved state")
            else:
                ensure(
                    e["verdict"] in {"unfinished", "no match", "invalid action"}, "Missing commit"
                )
        summary[m] = {
            "episodes": episodes,
            "ok": sum(e["verdict"] == "completed" for e in episodes.values()),
            "actions": sum(len(e["trace"]) for e in episodes.values()),
            "median_s": round(median(e["wall_ms"] for e in episodes.values()) / 1000, 2),
            "wrong": sum(e["verdict"].startswith("wrong") for e in episodes.values()),
        }
    return summary


def report():
    obs, labels = load("observations.json"), load("key.json")
    replays = load("replays.json")
    return {
        "models": summarize(load("runs.json"), labels, obs, replays),
        "desktop": desktop_scores(load("desktop.json")),
        "tasks": {k: goal(k) for k in TASKS},
        "cases": labels,
        "obs": obs,
        "kinds": KINDS,
        "hash": digest(obs),
        "version": replays["chromium"],
        "totals": dict(Counter(v["decision"] for v in labels.values())),
    }


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--source", type=Path, required=True)
    parser.add_argument("--desktop", action="store_true")
    args = parser.parse_args()
    runs = load_runs(args.source, args.desktop)
    if args.desktop:
        cards = desktop_scores(runs)
        (DATA / "desktop.json").write_bytes(encode(runs))
    else:
        obs, labels = load("observations.json"), load("key.json")
        validate(runs, obs)
        with guest("replay") as request:
            replays = request(proposals(runs))
        cards = summarize(runs, labels, obs, replays)
        (DATA / "runs.json").write_bytes(encode(runs))
        (DATA / "replays.json").write_bytes(encode(replays))
    for m, c in cards.items():
        print(m, {k: v for k, v in c.items() if k not in {"episodes", "rows"}})


if __name__ == "__main__":
    main()
