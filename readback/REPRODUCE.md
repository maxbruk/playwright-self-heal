# Rebuild the evidence

Use the two Docker builds and `$guest` flags in the [quick start](README.md#run-a-batch). Run these commands from `readback` in PowerShell 7.4 or newer. The orchestrator sends source files to the Linux VM, requests isolated runs and receives their outputs. No desktop, device, local directory, display or Docker socket is shared with the guest.

## Inspect a run

```powershell
docker @guest --entrypoint ruff readback:local check .
docker @guest --entrypoint ruff readback:local format --check .
docker @guest readback:local test
docker @guest readback:local bench > rerun.json
if ($LASTEXITCODE) { throw "Benchmark failed. Inspect rerun.json for evidence." }
Get-Content -Raw rerun.json | docker @guest -i --entrypoint python readback:local -c 'import sys,json,audit; print(*audit.audit(json.load(sys.stdin)),sep=chr(10))'
```

The 41 cases are ordered deliberately. Every policy starts empty. Memory uses only route names observed in earlier verified transactions during the same policy run.

| Policy | First choice | If the section opens a different field |
| --- | --- | --- |
| `exact` | A label matching the field, otherwise stop | Stop |
| `always` | Ask Qwen even on literal matches | Stop |
| `scan` | Matching label, otherwise display order | Try remaining sections in display order |
| `index` | Remembered section, then matching label, then display order | Try the matching label if still unvisited, then the remaining sections in display order |
| `reuse` | Same as `index`, with one Qwen prediction when neither memory nor a label matches | Same as `index` |

The receipt's `route` records how the first choice was made. Check `trace` to see which editor actually contained the requested field. An unexpected record or previous value stops the edit. A [separate example](README.md#when-a-section-name-matches-the-wrong-field) exercises a misleading label and a remembered alternative.

## Check the batch search order

`bench` and `profile` retain the policies used for their original measurements. The current `batch` command also defers previously inspected sections when there is no literal match or known route. The [paired experiment](ORDERING.md#reproduce-the-comparison) compares both orders on fixed and remapped menus. Choose **Route memory** in the offline ZIP to step through the paired receipts and see which earlier edits informed the search.

## Check the judge

Run five instrumented controls without loading the model. The GTK app performs deliberate extra writes in three cases. The test harness creates a fresh SQLite database in the guest for each run.

```powershell
docker @guest readback-rules:local controls > control-rerun.json
if ($LASTEXITCODE) { throw "Control run failed." }
Get-Content -Raw control-rerun.json | docker @guest -i --entrypoint python readback-rules:local -c 'import sys,json,audit; audit.audit_controls(json.load(sys.stdin))'
```

In [controls.json](evidence/controls.json), `state` describes the UI readback, `writes` lists Save requests seen by the app, `snapshot_verdict` grades the final contents and those requests, and `outcome` also checks the ordered `events` from the journal. SQLite rolls back trigger inserts when their transaction rolls back. A compensating update in a committed transaction remains visible. Only the successful control should retain a route.

The original `results.json` contains no trigger data. Fresh `bench` runs identify the journal as `sqlite-v1` and store `mutation_count` per trial. The evidence audit requires one update for each completion and zero for a hold or a dropped Save. The harness checks the exact row and values before publishing the count.

## Competing edits during review

The [concurrency study](CONCURRENCY.md#repeat-the-experiment) shows how to run six deterministic two-connection schedules with the rules-only image and audit both published versions.

## Repeat the position test

The fixed reference and new task definitions are in [rotation.py](lab/rotation.py). Each policy gets a fresh router for every request. The loaded Qwen instance is reused. The report checker reconstructs the actual inspection order from the chosen digit, verifies the expected number of actions, checks the recorded write and requires one observation per position.

```powershell
docker @guest readback:local rotate > cold-rerun.json
if ($LASTEXITCODE) { throw "Inspect cold-rerun.json for incomplete trials." }
Get-Content -Raw cold-rerun.json | docker @guest -i --entrypoint python readback:local -c 'import sys,json,positions; print(positions.inspect(json.load(sys.stdin))[1])'
docker @guest --entrypoint python readback:local positions.py > evidence/positions.svg
```

The SVG uses the checked-in rotation data. Rotation results are separate from the 205 development trials.

## Stock editor trial

Build the model image first. This optional layer installs Debian Mousepad and runs in the same restricted Linux VM. Use only the launcher. Do not attach a user directory or desktop.

```powershell
docker --context desktop-linux build -t readback:local .
docker --context desktop-linux build -f Editor.Dockerfile -t readback-editor:local .
docker @guest readback-editor:local test
docker @guest readback-editor:local editor > editor-rerun.json
```

The editor image enables the live Mousepad tests, including a draft change while the File menu is open. The other images skip these tests. The controller reads and edits through the AT-SPI accessibility bus. The judge reads the guest files only before and after the controller runs. A new directory and a new set of synthetic files are created per task. When AT-SPI opens the File menu, GTK can emit a warning about a missing trigger event. A successful trial requires reading the updated buffer in a fresh process and a matching directory comparison.

Use `editor --frames` in place of `editor` for a capture run. It emits lines of `OUTPUT filename base64` for mousepad-before.png, mousepad-draft.png, mousepad-reopened.png and mousepad.json. The normal command returns JSON.

## Rebuild the report from published inputs

The report image uses this repository's [field benchmark Dockerfile](../benchmarks/field/Dockerfile) for Playwright and Chromium. Run the following in a fresh working copy. The capture and report commands write the named screenshots and ZIP to `evidence`. Skip the capture command to rebuild the report from the recorded frames.

```powershell
function Receive-ReadbackArtifact {
    process {
        if ($_ -match '^OUTPUT ((?:fault-08-(?:Records|Sections|Editor|Draft|Review)|overview|explorer|search)\.png|readback\.zip) ([A-Za-z0-9+/=]+)$') {
            $path = Join-Path (Resolve-Path evidence) $Matches[1]
            [IO.File]::WriteAllBytes($path, [Convert]::FromBase64String($Matches[2]))
        }
    }
}
docker --context desktop-linux build -t browser-field:local ../benchmarks/field
docker @guest readback:local capture fault-08 | Receive-ReadbackArtifact
docker --context desktop-linux build -f Report.Dockerfile -t readback-report:local .
docker @guest readback-report:local | Receive-ReadbackArtifact
if ($LASTEXITCODE) { throw "Report validation failed." }
docker --context desktop-linux build --target rules -t readback-rules:local .
docker @guest --entrypoint python readback-rules:local bundle.py
```

`capture` repeats the literal Quantity route using the deterministic scanner. It captures five new frames without a model. The [packager](bundle.py) joins them to the saved results of nine studies. It validates the inputs and all four charts before embedding the traces, ten screenshots, CSS and JavaScript in one HTML file. The report reads no external resources.

The [renderer](render.py) opens the actual packaged page in offline Chromium. It checks the source record behind every one of the 205 matrix cells, steps through 121 selections across seven studies and verifies all 72 route memory comparisons. Those pairs account for 144 recorded attempts and share 12 warmup receipts. The renderer compares every displayed route with the recorded visits and checks chart enlargement on layouts down to 320 CSS pixels. The three previews are `overview.png`, `explorer.png` and `search.png`.

Rebuilding the rules image includes the updated ZIP for verification. The last command compares the uncompressed HTML with a fresh build and checks that the ZIP contains exactly one file. The same check runs in GitHub Actions. An edit to the template, styles, script, charts, screenshots or evidence requires a matching rebuild.

To publish a different run, examine `rerun.json` first. Replace the evidence file only after checking the complete audit, the traces, the claims in both READMEs and the expectations in `bundle.py` and `render.py`. Retain failure observations. Rebuild the report and rerun the tests before publishing. Timings should change between runs.
