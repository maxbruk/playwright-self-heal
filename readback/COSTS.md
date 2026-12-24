# The cost of a model that never speaks

**Zero inference calls still cost 621 MiB of peak driver memory.** The old `batch --qwen` path loaded a model before looking at the request. The four edits with matching labels needed no prediction. Waiting until the first unresolved menu brought median peak driver memory down to **24 MiB** on that workload. It also kept the inference library out of the process.

![Measured batch time and peak resident driver memory for rules, eager Qwen and on-demand Qwen. Direct labels used 621 MiB with eager loading and 24 MiB on demand. Both model configurations needed about 650 MiB when called.](evidence/costs.svg)

[Raw measurements](evidence/costs.json) · [Profiler](lab/profile.py) · [Workloads and order](lab/workloads.py) · [Chart and audit](costs.py) · [Loading policy](agent/ondemand.py)

## What changed in the agent

The profiler uses the original search order to isolate the cost of loading Qwen. With on-demand loading, a matching label or remembered route avoids a model call. The current `batch --qwen` command also [checks unexplored sections first](ORDERING.md) and skips inference when only one candidate remains. After the first call, the worker keeps the model in memory for the rest of the batch. Its receipt reports `loaded`, `calls`, `tokens`, `load_ms` and `rank_ms` under `model`. The model image still includes the checkpoint on disk.

**Rules remain the default.** On these menus all three policies took the same number of actions per workload. Once inference ran, both Qwen configurations used about 650 MiB of driver memory and more CPU time than rules. Delaying the load simply moves that cost to the first unresolved menu. In the separate [menu rotation study](README.md#can-qwen-find-a-field-when-the-menu-moves), Qwen did save actions.

## Three ways to do four edits

Each batch uses four records and one edit per record. The direct and repeated cases request `Fabric` four times. The direct menu contains `Fabric`. The repeated case hides it behind `Tailoring`. The last case requests `Postage`, `Currency`, `Resolution` and `Fabric` on the same indirect menu. The model sees only field and section labels.

| Workload | Policy | Actions | Tokens | CPU seconds | Load ms | Rank ms | UI ms | Wall range in ms |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Direct labels | Rules | 32 | 0 | 1.72 | 0 | 0 | 1,348 | 1,875–2,357 |
| | Qwen at start | 32 | 0 | 1.95 | 231 | 0 | 1,334 | 2,116–2,649 |
| | On demand | 32 | 0 | 1.70 | 0 | 0 | 1,332 | 1,885–1,935 |
| Same field | Rules | 38 | 0 | 1.99 | 0 | 0 | 1,629 | 2,148–2,210 |
| | Qwen at start | 38 | 82 | 3.02 | 240 | 399 | 1,612 | 2,706–2,862 |
| | On demand | 38 | 82 | 2.97 | 225 | 376 | 1,614 | 2,692–2,843 |
| New fields | Rules | 44 | 0 | 2.19 | 0 | 0 | 1,888 | 2,373–2,466 |
| | Qwen at start | 44 | 329 | 4.37 | 236 | 1,019 | 1,860 | 3,627–3,738 |
| | On demand | 44 | 329 | 4.53 | 223 | 1,043 | 1,889 | 3,672–3,781 |

Values are per-batch medians of three repetitions, except the wall range which shows the minimum and maximum. Medians by column need not add up. Token counts include the prompt. Each call generates one digit.

## How to read the measurements

The [schedule](lab/workloads.py) rotates each workload and policy through all three positions. All 27 batches used the same CPU-only Linux guest with two CPUs and 2 GiB of memory. Qwen2.5-0.5B-Instruct Q4_K_M used two threads. Every batch started a fresh Python worker with empty route memory. Every edit used a fresh GTK process and database. Every one of the 108 edits passed the UI and database checks with one recorded row update.

- **Wall time** starts before optional eager loading and input validation and ends when the batch returns. It includes app startup, setup and teardown. Worker startup, worker exit, display startup and result serialization are outside the timer.
- **UI time** covers navigation, editing, review and reopening, with inline loading and ranking subtracted. **Load** includes the native import and model construction. **Rank** includes prompt and grammar preparation and may include page faults. The summary reports the database judge separately and keeps setup and other overhead in `other_ms`.
- **CPU seconds** come from the change in cgroup `usage_usec` across the timed batch, including the app and display services. Concurrent work on two CPUs can use more CPU seconds than elapsed seconds.
- **Peak driver RSS** is the worker's `ru_maxrss`, including resident mapped pages. It excludes child processes and can include shared pages. The entire guest cgroup peaked at 1,065,811,968 bytes across all workloads, including caches. This single peak cannot be assigned to a policy.

These are repeated measurements of three synthetic inputs. The processes start fresh but the OS page cache may be warm. The sample is too small for broad latency claims. This study adds no tasks to the 205-attempt benchmark and does not estimate failure rates.

## Repeat the experiment

Use PowerShell 7.4 or newer from this directory. Build the model image and set `$guest` as shown in the [quick start](README.md#run-a-batch). Keep the same two-CPU, 2 GiB limits. The profiler reads cgroup v2 counters in the offline guest.

```powershell
docker @guest readback:local profile > fresh-profile.json
if ($LASTEXITCODE) { throw "Inspect the worker output before comparing costs." }
Get-Content -Raw fresh-profile.json | docker @guest -i --entrypoint python readback:local costs.py --stdin --summary
Get-Content -Raw fresh-profile.json | docker @guest -i --entrypoint python readback:local costs.py --stdin > fresh-chart.svg
```

Omit `--stdin` to inspect the published data. The [audit](costs.py) checks the schedule, fields, completion and mutation counts, routing, load placement and timing consistency before drawing. GitHub Actions regenerates the SVG from the saved measurements and compares it byte for byte. Timing changes on another machine are expected.
