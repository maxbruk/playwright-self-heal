"""Measure the real batch path in a fresh Python worker per observation."""

import json
import resource
import subprocess
import sys
from pathlib import Path
from time import perf_counter_ns

from agent.controller import Router
from agent.ondemand import OnDemand

from .batch import rehearse
from .run import dump, once
from .workloads import POLICIES, schedule, workload

CGROUP = Path("/sys/fs/cgroup")


def cpu_us() -> int:
    counters = dict(line.split() for line in (CGROUP / "cpu.stat").read_text().splitlines())
    return int(counters["usage_usec"])


def measure(name: str, policy: str) -> dict:
    if policy not in POLICIES:
        raise ValueError("Unknown policy")
    raw = workload(name)
    edits = []
    model = OnDemand()

    def execute(case, router, records):
        start = perf_counter_ns()
        load = model.load_ns
        rank = model.rank_ns
        timing = {}
        row = once(case, router, records=records, timings=timing)
        wall_ns = perf_counter_ns() - start
        load_ns = model.load_ns - load
        rank_ns = model.rank_ns - rank
        edits.append(
            {
                "field": case.goal.field,
                **{
                    key: row[key]
                    for key in ("route", "state", "outcome", "actions", "mutation_count")
                },
                "wall_ns": wall_ns,
                "inline_load_ns": load_ns,
                "rank_ns": rank_ns,
                "ui_ns": timing["transaction_ns"] - load_ns - rank_ns,
                "judge_ns": timing["judge_ns"],
            }
        )
        return row

    cpu_start = cpu_us()
    start = perf_counter_ns()
    if policy == "eager":
        model.load()
    router = Router("index") if policy == "rules" else Router("reuse", model)
    result = rehearse(raw, router, execute)
    wall_ns = perf_counter_ns() - start
    cpu = cpu_us() - cpu_start
    return {
        "workload": name,
        "policy": policy,
        "released": result["released"],
        "wall_ns": wall_ns,
        "guest_cpu_us": cpu,
        "driver_peak_kib": resource.getrusage(resource.RUSAGE_SELF).ru_maxrss,
        "model_load_ns": model.load_ns,
        "tokens": model.usage()["tokens"],
        "calls": model.usage()["calls"],
        "edits": edits,
    }


def experiment() -> None:
    data = {
        "model": "Qwen2.5-0.5B-Instruct Q4_K_M",
        "threads": 2,
        "guest_cpu_max": (CGROUP / "cpu.max").read_text().strip(),
        "guest_memory_limit": int((CGROUP / "memory.max").read_text()),
        "batches": [],
    }
    for repeat, name, policy in schedule():
        result = subprocess.run(
            [sys.executable, "-m", "lab.profile", "worker", name, policy],
            capture_output=True,
            text=True,
            timeout=60,
            check=False,
        )
        if result.returncode:
            raise SystemExit(f"Worker failed on {name} / {policy}: {result.stderr}")
        row = json.loads(result.stdout)
        data["batches"].append({"repeat": repeat + 1, **row})
        print(repeat + 1, name, policy, row["released"], row["calls"], file=sys.stderr, flush=True)
    data["guest_peak_bytes"] = int((CGROUP / "memory.peak").read_text())
    dump("results.json", (json.dumps(data, indent=2) + "\n").encode())
    if not all(r["released"] for r in data["batches"]):
        raise SystemExit("Unreleased batch. Inspect the profile before comparing costs.")


if __name__ == "__main__":
    if len(sys.argv) == 4 and sys.argv[1] == "worker":
        print(json.dumps(measure(sys.argv[2], sys.argv[3])))
    elif len(sys.argv) == 1:
        experiment()
    else:
        raise SystemExit("Expected profile")
