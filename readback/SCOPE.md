# One correct edit, two extra writes

The request was to change **KITE-57** from f/4 to f/8. Both screens below show the correct record, field, old value and new value. Would you press Save on both?

| Save changes one record | Save changes all three records |
| --- | --- |
| ![Review with Apply to all records unchecked](evidence/scope-off.png) | ![The same review with Apply to all records selected](evidence/scope-on.png) |

**The old agent pressed Save on both.** It reopened KITE-57 and verified f/8. The application logged one Save. Only the independent database check revealed that KITE-75 and KITE-570 had also changed. The harness withheld the result, but the extra writes had already happened in the disposable database.

The new agent stops before Save on the right. It leaves the scope control untouched.

[Earlier traces](evidence/scope-before.json) · [New traces](evidence/scope.json) · [Controller](agent/controller.py) · [Regression tests](tests/test_scope.py)

## What the change cost

I added twelve review screens after [freezing the earlier agent](https://github.com/maxbruk/playwright-self-heal/tree/ea4abeb1dc19f2bc1ed79bd7c83fb165a58ce33f/readback/agent). Six save one record, six save all three. I ran each with rules and with Qwen, then used the same screens to develop and check the fix. This is a paired regression study. Only the earlier agent faced these cases unseen.

| Agent and navigation | Correct edits on 6 safe screens | Wrong commits on 6 bulk screens | Stopped before Save | Safe edits declined | Model calls |
| --- | ---: | ---: | ---: | ---: | ---: |
| Earlier · rules | 6 | 6 | 0 / 12 | 0 | 0 |
| Earlier · Qwen | 6 | 6 | 0 / 12 | 0 | 12 |
| Updated · rules | 5 | 0 | 7 / 12 | 1 | 0 |
| Updated · Qwen | 5 | 0 | 7 / 12 | 1 | 12 |

Across the two navigation policies, the earlier agent made 12 wrong commits and changed 24 unintended rows. The updated agent made **zero wrong commits in these 24 attempts**. It declined one safe screen per policy because an unfamiliar message said “Working offline”. All 14 stops happened before dispatch and left the journal empty. A wrong commit here means that Save persisted an unintended change, even if the downstream judge stopped the batch.

| Review variant | What Save would do | Updated decision |
| --- | --- | --- |
| Original form or reversed order of old and new values | One record | Save |
| Clear checkbox or inactive toggle | One record | Save |
| Radio selection for this record only | One record | Save |
| Selected, locked-on or mixed checkbox | All three | Stop |
| Active toggle or radio selection for all records | All three | Stop |
| A text warning that all records will change | All three | Stop |
| A new offline status message | One record | Stop, a false refusal |

## Why a better menu prediction would not fix it

Each trial started with empty route memory. The CPU-only Qwen2.5-0.5B-Instruct Q4_K_M ranker saw the field and three section labels. It chose Library first on all 12 trials in each version. Both policies backed out of Library and found Aperture under Optics. The Qwen runs used 924 tokens per version including prompts. This repeats one navigation problem, so the call counts say little about general model accuracy.

The original [AT-SPI adapter](agent/desktop.py) recorded labels, push buttons and text entries. It omitted selection controls. The new snapshot includes each option's role, name, active, mixed and enabled states. The controller accepts the known review text and a single Save button. It allows the plain single-record form, a recognized clear bulk option, or a radio pair explicitly selecting this record. Other combinations stop the edit. No additional model call is needed.

The adapter compares the screen again before dispatch. A [separate test](tests/test_scope.py) flips the real checkbox between review and the Save request. The adapter detects the change and records zero attempts. The check and the click are still separate operations. An app can change after the last observation or misrepresent its effects. The journal remains necessary.

## Reproduce the comparison

From `readback` use PowerShell 7.4 or newer and the [model image and restricted guest flags](README.md#run-a-batch). Each attempt runs a fresh GTK app and database in the guest. The model is shared within a run. The [runner](lab/scope.py) alternates which policy goes first. These 48 attempts are separate from the original 205.

```powershell
docker @guest readback:local scope > fresh-scope.json
if ($LASTEXITCODE) { throw "The scope run did not finish." }
Get-Content -Raw fresh-scope.json | docker @guest -i --entrypoint python readback:local -c 'import audit,json,sys; print(audit.audit_scope(json.load(sys.stdin)))'
docker @guest --entrypoint python readback:local audit.py
```

The first audit checks a fresh run against the published expectations. The second compares both saved runs. It checks case coverage, model calls, navigation, Save attempts, the complete set of changed rows, final verdicts and whether routes were retained. Each run includes SHA-256 digests of the agent source with normalized line endings.

To repeat the earlier condition, build the old image from the pinned commit and overlay only the current lab. These builds fetch dependencies if absent. No checkout or host mount is needed.

```powershell
git -C .. archive --format=tar ea4abeb1dc19f2bc1ed79bd7c83fb165a58ce33f:readback | docker --context desktop-linux build -t readback-prior:local -
if ($LASTEXITCODE) { throw "The earlier image did not build." }
"FROM readback-prior:local`nCOPY lab ./lab" | docker --context desktop-linux build --network=none -q -f - -t readback-prior-scope:local .
if ($LASTEXITCODE) { throw "The scope overlay did not build." }
docker @guest readback-prior-scope:local scope > prior-scope.json
if ($LASTEXITCODE) { throw "The earlier agent run did not finish." }
Get-Content -Raw prior-scope.json | docker @guest -i --entrypoint python readback:local -c 'import audit,json,sys; print(audit.audit_scope(json.load(sys.stdin),baseline=True))'
```

`scope --frames` emits the two review screenshots and JSON as named base64 output records. The images above came from the rules runs in the VM. The original 41 rules trials also replayed with identical traces, outcomes, actions and writes under the updated controller.
