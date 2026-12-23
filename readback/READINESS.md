# Can an agent wait without clicking twice?

The earlier adapter saw a disabled Save button and stopped. That was costly when an app needed a fraction of a second to validate a form. In one trial, Readback finished reviewing a kiln temperature at 31 ms. Validation took 530 ms. The updated agent waited, checked the form again and pressed Save once at 552 ms.

![Ten GTK validation scenarios under the default rules policy. The updated agent completed three additional delayed edits and stopped on six other screens.](evidence/readiness.svg)

[Earlier traces](evidence/readiness-before.json) · [Updated traces](evidence/readiness.json) · [Adapter](agent/desktop.py) · [Evidence checker](timelines.py)

## Six additional edits with the same inference budget

I froze the [earlier adapter](https://github.com/maxbruk/playwright-self-heal/tree/6f42ba0e2383cd805389d5487da08a9eff77f022/readback/agent) and [updated adapter](https://github.com/maxbruk/playwright-self-heal/tree/9a2dcc7dc7aaabdd35ea186c9343fb2fa74329f1/readback/agent) before adding the [ten native schedules](lab/validation.py). Each ran once with rules and once with a local Qwen ranker. This produced 40 attempts on a synthetic GTK form, separate from the original benchmark.

| Adapter | Navigation | Verified edits / 10 | Stopped before Save | Wrong commits | UI actions | Calls | Tokens |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Earlier | Rules | 1 | 9 | 0 | 73 | 0 | 0 |
| Updated | Rules | 4 | 6 | 0 | 82 | 0 | 0 |
| Earlier | Qwen | 1 | 9 | 0 | 65 | 10 | 791 |
| Updated | Qwen | 4 | 6 | 0 | 74 | 10 | 791 |

With each policy, the updated agent completed all four unchanged forms ready within the budget. The three extra completions added nine actions per policy. Each needed one Save and two clicks to reopen the record and section. Every completed trial produced exactly one requested update in the database journal. Every stop left the Save log and journal empty.

The [runner](lab/readiness.py) alternates policy order. Each attempt starts with empty route memory, a fresh app process and a new database. The ten schedules rotate among three edits for mass, lot code and kiln temperature. Qwen2.5-0.5B-Instruct Q4_K_M runs on two CPU threads. It chooses a section using one generated digit per trial. The controller alone decides whether to save. Qwen saved eight navigation actions per version on these menus. Three repeated field names give little evidence about its performance elsewhere.

## What the agent waits for

The controller first verifies the record, field, original and proposed values, and [scope](SCOPE.md). At the point of Save the adapter gives that same button up to 800 ms to become enabled. While it stays disabled the adapter pauses for at most 40 ms between observations. It stops on a changed review, missing or duplicate control, or a replacement accessibility object with the same name.

Once the button is enabled, the adapter takes one more snapshot before dispatch. It checks the button's identity and state again. The wait involves no clicks and no model requests. After dispatch an interrupted or refused action remains uncertain. Readback never retries Save automatically.

**The six stops per policy have different costs.**

- One validation was scheduled to finish after the budget and one stalled. Both cost about 800 ms of waiting. The earlier adapter would have returned immediately.
- A warning expanded the write to all records. Another form added a second Save button. Neither received a click.
- Two changes were harmless in the fixture. One replaced the original button with a new one, the other added “Local validation complete”. The updated adapter declined both. It has no general way to prove those changes are harmless in another app.

The graph uses the updated rules run, with the earlier decision in the second column. Time starts in the GTK process when validation begins. The wait budget starts later, after the first stable review. A white marker comes from the app enabling Save. Each line ends when the app receives a click or when the controller returns without saving. The JSON also includes the later return after a successful readback. Both processes use the same monotonic clock.

This is one observation per policy and schedule. The schedules exercise a known class of failure and some overlap the unit tests. Timings vary with scheduling. The deadline limits the readiness decision, and a blocking accessibility call can still take longer. A screen can also change between the final observation and the click.

## Reproduce in the Linux VM

From `readback` in PowerShell 7.4 or newer, build the model image and set `$guest` as in the [quick start](README.md#run-a-batch). The test and inference guests use private displays without network access or host mounts.

```powershell
docker @guest readback:local readiness > readiness-rerun.json
if ($LASTEXITCODE) { throw "Inspect the guest output." }
Get-Content -Raw readiness-rerun.json | docker @guest -i --entrypoint python readback:local timelines.py --stdin
docker @guest --entrypoint python readback:local timelines.py --summary
```

The first audit checks the new recording. The summary reads the published pair. It checks paired coverage, model calls, event order, dispatch counts, exact writes and row mutations. A click on a schedule outside the four permitted cases fails the audit. CI regenerates the SVG from the saved evidence.

To run the earlier condition with the same lab, use the following build steps. The initial image build may fetch dependencies.

```powershell
git -C .. archive --format=tar 6f42ba0e2383cd805389d5487da08a9eff77f022:readback | docker --context desktop-linux build -t readback-prewait:local -
if ($LASTEXITCODE) { throw "The earlier image did not build." }
"FROM readback-prewait:local`nCOPY lab ./lab" | docker --context desktop-linux build --network=none -q -f - -t readback-prewait-lab:local .
if ($LASTEXITCODE) { throw "The validation lab did not build." }
docker @guest readback-prewait-lab:local readiness > readiness-prior.json
if ($LASTEXITCODE) { throw "The earlier adapter did not finish." }
Get-Content -Raw readiness-prior.json | docker @guest -i --entrypoint python readback:local timelines.py --stdin
```
