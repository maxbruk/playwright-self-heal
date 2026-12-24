# Browser failures and desktop actions

[Download the interactive report](https://github.com/maxbruk/playwright-self-heal/raw/refs/heads/master/docs/assets/browser-and-desktop.zip) · [Browser evidence](data/observations.json) · [Model responses](data/runs.json) · [Desktop actions](data/desktop.json)

Extract the ZIP and open the HTML file in a browser. The report includes its data and guest screenshots. It works offline. Select any cell to compare decisions, or open **Desktop replay** and step through a task. The orange marker shows the next click.

## What would a reviewer miss by reading the classification score?

The rules chose the right action in 40 of 48 cases. Only 27 outcomes held up after checking the proposed button against the original assertion. A plausible selector can point at the wrong operation.

Look at **B27**. Two seats should be held. The rules and Qwen4 chose a button that reserves parking. Gemma selected the correct control. Inkling raised a false alarm. In **B43**, all four systems picked the wrong action. These examples explain why model output needs a separate browser check.

| System | Right decision | Verified outcome | Correct repairs out of 16 | Missed defects out of 24 | False alarms out of 24 | Same answer twice |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Rules | 40 | 27 | 3 | 8 | 0 | 48 |
| Qwen4 35B A3B Cyber | 39 | 33 | 10 | 9 | 0 | 42 |
| Gemma 4 26B A4B | 37 | 32 | 11 | 7 | 4 | 48 |
| Inkling 2 Mini | 42 | 41 | 11 | 2 | 4 | 45 |

**Trade-off.** Inkling missed the fewest defects and spent about 2.16 seconds per decision at the median. Qwen4 took 259 ms. The rules took 0.38 ms and identified every simulated outage. Keeping an independent HTTP failure check makes sense even when a model is available.

## How the cases were held out

1. [Eight workflows](scenarios.py) cover appointments, subscriptions, order returns, cinema seats, warehouse transfers, support cases, team invitations and publishing. Each has a passing reference state and six mutations. Two require selector changes, one needs a wait and three are product failures.
2. [Capture](capture.py) opens isolated Chromium contexts with local Playwright routes. It checks that every clean control works, that every mutation fails, that the reference selector repairs work and that the disabled control recovers on readiness. It saves a compact error derived from the browser outcome, the test source, the pruned DOM and the HTTP responses.
3. [Observations](data/observations.json) and [labels](data/key.json) were frozen before the model runs. They are separate from the project's original eight development cases. A second capture reproduced both hashes. No labeled examples, per-case IDs, oracle state or earlier answers enter the browser prompt. Only the scorer needs the label file to grade browser decisions. Model training data is unknown.
4. [Inference](inference.py) calls the existing deterministic analyzer in heuristic mode, or asks Basalt directly for one JSON decision and a button ID. The options are repair, wait or report. This measures each model before production overrides. A missing provider cannot silently substitute a rule answer. Invalid outputs receive no credit.
5. [Replay](targets.py) runs each distinct case and selector combination once in a new browser context inside a Linux VM. All systems share those [39 replay outcomes](data/replays.json). A repair earns credit only if the exact visible, enabled button produces the original expected text. The benchmark never executes model code. This measures a proposed click, not a merged code patch.
6. [Scoring](score.py) uses the first pass for all outcome counts. A second shuffled pass measures exact decision and selector agreement. Neither repeated trials nor retries increase the sample size. A false alarm means reporting a recoverable case. A missed defect means failing to report a product failure.

These are controlled faults with repeated structure across eight flows. They do not establish error rates on production applications. The small sample cannot reliably separate similar scores.

## Computer use on an isolated desktop

The [native Tk application](desktop.py) runs on a private 800 × 500 Xvfb display. Each [goal](tasks.py) opens a fresh application. Agents have seven actions to choose a department, select a record, update a value and save. Save ends the task. The grader checks the actual record, field and value. Every response is either a normalized click or one to four digits sent to a focused number field. Invalid actions stop the attempt. The screenshots come from the guest framebuffer.

The vision models receive pixels, the goal and their prior actions. The [OCR baseline](computer.py) matches Tesseract words to a fixed instruction grammar and the visible field value. That specialization helps on a consistent interface. The desktop score measures one application and one attempt per task. It should not be compared numerically with the browser score. The baseline's episode time includes OCR. Per-action latency is shown for models only.

This is a custom benchmark, independent of [NVIDIA NOCA](https://github.com/NVIDIA/NOCA). [The guest launcher](vm.py) requires the Docker Desktop WSL2 Linux VM and fails closed on a different kernel. Runtime targets have a read-only root, temporary storage, no external network, no host directories or display, no shared clipboard, no Docker socket and no added input devices. The guest receives bounded actions over standard input. Only the driver communicates with the loopback Basalt server. The VM is shared infrastructure, with a disposable container per run and a reset app per task.

| Desktop system | Completed | Wrong saves | Actions | Median episode |
| --- | ---: | ---: | ---: | ---: |
| OCR rules | 7/8 | 0 | 33 | 1.31 s |
| Qwen4 | 7/8 | 0 | 34 | 2.84 s |
| Gemma 4 | 1/8 | 0 | 40 | 5.26 s |
| Inkling 2 Mini | 4/8 | 2 | 42 | 20.42 s |

Try replaying **D03** with Qwen4 and Inkling. Both emitted the digits 37. Qwen4 focused the input first. Inkling clicked above the field, so the input stayed at 10 and Save committed the wrong value. In **D02**, Gemma correctly selected Evening, then clicked it repeatedly until its action budget expired.

## Timing, hardware and cost

- Windows, RTX 5070 Ti 16 GB, local Basalt and [revision-pinned model packs](packs.json). Each pack is checked against its SHA-256 before launch. A private port keeps the benchmark separate from existing clients.
- One model at a time, 8,192 context, FP16 KV cache, dynamic vision, one slot, greedy decoding and a 1,536-token output cap. Reasoning effort was requested as none. The models differ in tokenization, compression and decoding, and Inkling still consumes reasoning tokens.
- One unrelated warm-up precedes the timed browser runs. The median and nearest-rank p95 use all 96 decision times per system. Times include the local API round trip for models. Browser capture, replay and weight loading are excluded. Desktop tasks show end-to-end episode time, including input dispatch and screenshot collection.
- The NVML total-energy counter measures whole-GPU consumption during the two browser passes, including other GPU activity. GPU cost at the chosen electricity price is illustrative. CPU energy, cooling, hardware purchase and model loading are excluded. The local runs incurred no metered inference fees.

## Reproduce the scorecard

From the repository root with Python 3.12 and uv, verify scores and the embedded frames without a GPU or model download.

```sh
uv sync --frozen --extra dev
uv run python -m benchmarks.field.render --check
uv run pytest benchmarks/field/test_field.py -q
```

To recapture the authored fixtures, install Chromium with `uv run playwright install chromium` and run `uv run python -m benchmarks.field.capture`. This executes fixed synthetic controls with no model input. It compares hashes and refuses to overwrite the published dataset. With Chromium installed, run `uv run pytest benchmarks/field` to check every frame and the phone layout in the actual downloadable report.

### Replay saved desktop actions without a model

Did typing **37** actually update the record? The [replay verifier](verify_desktop.py) starts the real Tk app from scratch for each episode. It compares the captured PNG to the original 18-character SHA-256 prefix **before every action** and once more at the end. It checks the app's saved record and verdict separately. If the screen differs, replay stops before dispatching the next action.

From the repository root in PowerShell 7 with Docker Desktop's WSL2 engine, build the guest once and pipe in the [traces](data/desktop.json). The build needs package downloads on first use. Replay runs offline with no mounts, model, GPU or host display.

```powershell
docker --context desktop-linux build -t browser-field:local benchmarks/field
$guest = @(
    '--context', 'desktop-linux', 'run', '--rm', '--init', '--network', 'none',
    '--read-only', '--cap-drop=ALL', '--security-opt=no-new-privileges',
    '--pids-limit', '160', '--memory', '2g', '--cpus', '2', '--shm-size', '128m',
    '--tmpfs', '/tmp:rw,noexec,nosuid,nodev,size=256m,mode=1777', '--user', '10001:10001'
)
Get-Content -Raw benchmarks/field/data/desktop.json | docker @guest -i browser-field:local verify-desktop
```

The original guest matched **181 frame checks** across 149 actions and 32 final screens. Repeated screens count each time. Replay reproduced 19 correct saves, both wrong saves, seven exhausted action budgets and four early stops. Moving the first click in the rules trace for D01 to the middle column caused a mismatch before action two.

This checks what the recorded actions did. It cannot recover rejected model replies, verify inference timing or establish that a model would choose the same actions again. Replay preserves up to one second of the recorded pause before a click with the number field focused because Tk can interpret rapid clicks as a double-click. Changes to fonts or screenshot tooling can also change the PNG bytes. Investigate the first mismatch before comparing results.

### Run new trials on Windows

Use a Basalt installation with its Python environment and the three exact pack files listed in [packs.json](packs.json) in its models folder. The GPU must support the NVML total-energy counter. Docker Desktop must be running with its WSL2 engine. Setup needs network access for the image build. Trials have networking disabled inside the guest.

```powershell
$root = 'C:\path\to\basalt'
$out = '.heal_artifacts\field-run'
New-Item -ItemType Directory -Path $out
docker --context desktop-linux build -t browser-field:local benchmarks/field
uv run python -m benchmarks.field.probe $out
foreach ($id in 'rules','qwen','gemma','inkling') {
    uv run python -m benchmarks.field.basalt $id --root $root --out $out
    uv run python -m benchmarks.field.basalt $id --root $root --out $out --desktop
}
```

Each runner refuses to replace a previous trial. Keep a distinct output folder for each experiment. The following maintainer commands replace the checked-in score data, chart and report. Review the diff and update any narrative results before publishing a new run.

```powershell
uv run python -m benchmarks.field.score --source $out
uv run python -m benchmarks.field.score --source $out --desktop
uv run python -m benchmarks.field.render --source $out --output $out
```

The report archive contains one HTML file. It embeds only the referenced synthetic screenshots and public evidence. Model weights and engine logs stay outside the repository.
