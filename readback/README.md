# Readback

**When does a half-billion-parameter model deserve a place in a desktop agent?** I built a native Linux work-order app and gave five navigation policies the same job. Find a record, change one value and prove what actually persisted. One policy uses a local Qwen model to pick a section with a single generated token.

[**Explore nine studies offline (ZIP)**](https://github.com/maxbruk/playwright-self-heal/raw/refs/heads/master/readback/evidence/readback.zip) · [Inspect the results](evidence/results.json) · [Read the controller](agent/controller.py) · [Run a batch](#run-a-batch)

![Five navigation policies on 41 tasks each. Rules with memory and Qwen with memory both finished 31. Qwen saved 10 UI actions, while rules finished sooner.](evidence/overview.png)

**Extract the ZIP and open `Readback.html` offline.** Start with **Review scope** and select **Bulk checkbox selected**. The earlier agent reported success while two other rows changed. Switch to **Harmless status message** to see the cost of the fix. The stricter controller also refused a valid edit.

## Explore the evidence

Choose a study, then a case. Expand the record below the comparison to inspect the underlying JSON. The report uses recorded traces and screenshots. It runs without a model, a server or access to a desktop.

| Study | What to look for | Evidence |
| --- | --- | ---: |
| [Main study](#what-earned-its-compute) | Rules and Qwen both completed 31 of 41 tasks. Which used fewer actions? | 205 attempts |
| [Review scope](SCOPE.md) | One Save changed three records. What did the agent miss? | 48 attempts |
| [Save timing](READINESS.md) | Six more edits completed after a bounded wait. | 40 attempts |
| [Other writers](CONCURRENCY.md) | A record changed during review, then changed back. | 12 attempts |
| [Write audit](#could-the-app-still-write-the-wrong-data) | The final database can hide an extra update. | 5 controls |
| [Text editor](#does-it-work-outside-the-test-app) | A stock Linux editor replaced the purpose-built app. | 18 attempts |
| [Menu order](#can-qwen-find-a-field-when-the-menu-moves) | The correct answer moves through four menu positions. | 96 attempts |
| [Route memory](ORDERING.md) | Does checking unfamiliar sections first help when the field moves? | 144 attempts + 12 warmups |
| [CPU cost](COSTS.md) | Loading a model took memory even when it made zero predictions. | 27 batches |

The studies use different task sets, app versions and units. Each tab keeps its own counts. [Rebuild the explorer](REPRODUCE.md#rebuild-the-report-from-published-inputs) or [inspect the packaging checks](bundle.py).

<details>
<summary>Preview the review comparison</summary>

![An earlier controller changed three rows. The updated controller declined Save on the same request. The two guest screenshots show the checkbox that controls the scope.](evidence/explorer.png)

</details>

## The mistake that motivated it

In [desktop trial D03](../benchmarks/field), a model missed the quantity field, typed 37 and saved 10. Checking the button click would have missed the error. Readback checks focus, the actual draft, a separate review screen and the reopened record. An independent judge compares every cell and the Save log in SQLite.

| Draft captured inside the VM | Review captured inside the VM |
| --- | --- |
| ![Quantity entry reads 137](evidence/fault-08-Draft.png) | ![Review now says 1370](evidence/fault-08-Review.png) |

**Fault 08.** The app adds a zero between editing and review. The agent refuses Save. The database stays at 10.

### Can one correct Save change three records?

[**Compare the two review screens**](SCOPE.md). An “Apply to all records” checkbox escaped the original accessibility snapshot. The old agent reopened the right value while two neighboring records also changed. On twelve new review variants per policy, the updated controller stopped all six bulk edits before Save. It also declined one safe edit because of an unfamiliar status message.

### Did the agent actually try to save?

The [dispatch tests](tests/test_dispatch.py) exercise the gap between a correct review and the click. A Save button that stays disabled, a duplicate Save button, or a changed Mousepad draft while the File menu is open stops the edit with **zero attempts**. Both adapters count an attempt immediately before invoking the accessibility action. If the action refuses the click or the connection drops, the receipt stays **uncertain** even when the database log is empty. The agent never retries Save automatically. These regression tests are separate from the published benchmark totals.

### What if the app is still validating the form?

[**Inspect the Save timeline**](READINESS.md). With an 800 ms readiness budget, both rules and Qwen completed three more edits each on ten new schedules. The adapter checks that the original button and review are unchanged before dispatch. It stopped on a new bulk warning, a duplicate Save button and two harmless changes. No model calls or clicks were needed while waiting.

### Could the app still write the wrong data?

**A single Save produced three updates.** In one deliberately faulty run the app wrote `COBALT-81` from 10 to 37, changed `COBALT-18` from 10 to 37, then put the second record back to 10. The final database and the Save log looked correct. The original judge accepted that run and a duplicate update.

I added [SQLite triggers](lab/journal.py) to record each committed row operation after setup. The harness releases the batch and retains new routes only when the UI check and independent judge both pass. These five controlled runs use the same literal request, with one Save each and no inference. **They are separate from the 205 benchmark attempts.**

| App behavior | Reopened target | Final database and Save log | Row operations | New verdict |
| --- | --- | --- | ---: | --- |
| Correct update | 37 | Pass | 1 | Accept |
| Overwrite a neighbor | 37 | Reject | 2 | Reject |
| Repeat the same update | 37 | Pass | 2 | Reject |
| Overwrite and restore a neighbor | 37 | Pass | 3 | Reject |
| Drop the Save | 10 | Unconfirmed | 0 | Unconfirmed |

I replayed all 205 development attempts with the journal enabled. The 121 completions each produced one expected row operation. The remaining 84 produced none. Every outcome, UI action count and decision trace matched the original report. This replay checks the same tasks again and adds no new examples.

[Read the five traces](evidence/controls.json) · [Reproduce the controls](REPRODUCE.md#check-the-judge) · [Inspect the regression tests](tests/test_journal.py)

The journal detects defects in the disposable database after they happen. It assumes the app leaves the triggers intact. It cannot roll back actions in another system.

### What if someone else edits the record during review?

[**See the six concurrency tests**](CONCURRENCY.md) · The first version overwrote another writer’s 19 with the requested 37 and reported success. A conditional update in the GTK app now rejects all four stale drafts while allowing both valid edits. Readback reports a conflict and stops without a second Save.

## Does it work outside the test app?

I installed **Mousepad 0.5.10-2**, an unmodified Linux text editor, in the guest. The [editor adapter](agent/editor.py) opens allowlisted documents, checks the filename and header, finds one exact record and verifies the full buffer before choosing **File → Save** through AT-SPI. It closes that process and opens the file in a fresh editor. A [separate judge](lab/transfer.py) compares the final directory with the expected bytes of all four files.

| Before editing Stock.txt | Reopened in a fresh process |
| --- | --- |
| ![Three similar keys in Mousepad each have quantity 10](evidence/mousepad-before.png) | ![Only COBALT-18 now has 37, while its neighbors still read 10](evidence/mousepad-reopened.png) |

**18 trials, with [the complete trace](evidence/mousepad.json).** Each policy verified five edits and refused four requests involving a duplicate ID, an unexpected prior value, a missing record or a malformed line. Neither changed an unintended byte in the fixture directory. Qwen made four calls and inspected exactly the same documents as menu-order search. The rules alone were enough here.

This checks whether the approach transfers to a stock application with a different adapter. The document format and contents are controlled, the task names overlap the first suite and the file list comes from the harness. Mousepad has no separate review screen. Its adapter verifies the full draft again with the menu open. [Run this trial](REPRODUCE.md#stock-editor-trial).

## What earned its compute?

| Navigation policy | Completed / 41 | Held | Unconfirmed | UI actions | Model calls | Tokens | Time |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Literal match only | 6 | 34 | 1 | 100 | 0 | 0 | 5.1 s |
| Inspect sections in order | 31 | 9 | 1 | 343 | 0 | 0 | 14.5 s |
| **Rules with memory** | **31** | 9 | 1 | 299 | 0 | 0 | **12.5 s** |
| Qwen, one guess | 22 | 18 | 1 | 221 | 38 | 3,093 | 15.6 s |
| Qwen with recovery and memory | **31** | 9 | 1 | **289** | 10 | 825 | 14.4 s |

**Rules with memory are the default.** They matched the highest completion count and finished fastest among the three policies that reached it. Adding Qwen saved ten actions at the cost of 1.9 seconds in this run. Recovery, literal matching and reuse together cut calls from 38 to 10 versus a single model guess at each eligible menu. The comparison changes several things at once. It cannot attribute that difference to memory alone.

All five policies share the same write checks. **Zero incorrect writes were observed across the 205 attempts.** There were 30 normal tasks, one recoverable menu remapping, nine faults requiring a stop and one dropped Save in each set of 41. A held task earns zero completions. A dropped Save remains unconfirmed even if the UI looks normal.

### What if the model never gets called?

Four edits with matching labels used **621 MiB** of median peak driver memory with Qwen loaded at startup. Loading it on demand brought that down to **24 MiB**. Both versions made zero predictions. When a menu did need inference, both used about 650 MiB. The [CPU and memory study](COSTS.md) compares 27 batches and includes the raw measurements.

## Can Qwen find a field when the menu moves?

![Cold-start test with each answer in every position. Qwen got 29 of 48 first choices correct, but only three fields were correct in all four rotations.](evidence/positions.svg)

After freezing the [controller and prompt at 886dc98](https://github.com/maxbruk/playwright-self-heal/tree/886dc982522a71a9edae55134dabbd3528fe21c8/readback/agent), I introduced twelve new field-to-section pairs across three menus. Each correct section appeared once in each of four positions. Both policies started every task without route memory. Their execution order alternated. All 96 trials used the same GTK application as the development suite.

| Cold policy | Correct first choice | Completed | UI actions | Tokens | Time |
| --- | ---: | ---: | ---: | ---: | ---: |
| Inspect in menu order | 12 / 48 | 48 / 48 | 528 | 0 | 21.8 s |
| Qwen then inspect remaining sections | 29 / 48 | 48 / 48 | 470 | 3,888 | 28.1 s |

**An early hit and a reliable edit are different measurements.** Qwen found Technician, Paper size and Brightness immediately in all four positions. For Author, it succeeded immediately only in the first and third positions. It saved 58 UI actions in total and added 6.3 seconds. The rotations share the same twelve intents, so these 48 menus tell us about order sensitivity in one application.

[Inspect every trace](evidence/rotation.json) · [Check the paired results](positions.py) · [Read the new tasks](lab/rotation.py)

### Inspect a recovery in the original 41 tasks

In `new-01`, Qwen opened Rates for Quantity. The editor said Price. Readback backed out, inspected other sections and found Quantity under Stock. In `repeat-01` it reopened Stock on a different record without inference. In `fault-11`, the same label now led to Price. The controller rejected that stale route, found Quantity again and verified the write. This is why a remembered route can influence navigation without granting permission to edit.

| Component | Responsibility |
| --- | --- |
| [Planner](agent/model.py) | Qwen2.5-0.5B-Instruct Q4_K_M with llama.cpp, two CPU threads and one grammar-constrained digit. It sees a field and numbered labels. Record IDs, old values and new values stay outside the prompt. |
| [Controller](agent/controller.py) | Checks the literal target and expected previous value. Tries each reversible section at most once. Reuses section names only after a verified task, keyed by field and the unordered menu labels. |
| [Desktop adapter](agent/desktop.py) | Reads the Linux accessibility tree via AT-SPI in a separate GTK process. Requires two matching observations, rechecks the view before acting and targets an enabled control with a unique role and name. |
| [Native target](lab/desk.py) | Displays actual forms, persists records in SQLite and injects [specified faults](lab/cases.py). Runs on a private Xvfb display. |
| [Judge](lab/run.py) | Compares the entire database, Save log and committed row operations to the single requested edit. The original report predates row-level tracking. |
| [Evidence audit](audit.py) | Detects missing or duplicate attempts, inconsistent token counts, unexpected writes and unsupported verification claims in the saved report. |

## Run a batch

The supported target is Docker Desktop's x86-64 WSL2 Linux VM. In PowerShell 7, from this directory, build the smaller rules-only image first. Build steps fetch dependencies. All runtime commands below use a new offline guest with a read-only root, bounded resources and no host directories or display attached.

```powershell
docker --context desktop-linux build --target rules -t readback-rules:local .
$guest = @('--context','desktop-linux','run','--rm','--init','--network','none',
  '--read-only','--cap-drop=ALL','--security-opt=no-new-privileges',
  '--pids-limit','160','--memory','2g','--cpus','2','--shm-size','128m',
  '--tmpfs','/tmp:rw,noexec,nosuid,nodev,size=256m,mode=1777','--user','10001:10001')
docker @guest readback-rules:local test
Get-Content -Raw example.json | docker @guest -i readback-rules:local batch
```

[The sample](example.json) changes two similar records. Supply up to four records with one to four uniquely mapped sections and up to sixteen distinct edits. Each request specifies `record`, `field`, `before` and `after` as literal strings. The launcher streams a copy through standard input. It returns a replacement set only if every change passes both UI verification and the database check. The original file stays untouched. Full receipts include supplied values, so use non-sensitive data.

### When a section name matches the wrong field

Change the room from 3 to 4. The **Room** button opens **Floor**, which also reads 3. The actual **Room** field lives under **Booking**. In [this three-edit example](example-sections.json), both the rules and Qwen configurations [previously stopped](https://github.com/maxbruk/playwright-self-heal/tree/301bdfe6209d4d587e81d0aed8305c0108d9ecd2/readback) at the first editor without making a change.

```powershell
Get-Content -Raw example-sections.json | docker @guest -i readback-rules:local batch
```

| Request | Sections inspected by the rules | UI actions |
| --- | --- | ---: |
| STAY-27 · Room 3 → 4 | Room → **Booking** | 10 |
| STAY-72 · Room 5 → 7 | **Booking** from memory | 8 |
| STAY-27 · Rate 120 → 105 | Guests → **Billing** | 10 |

Readback checks the record and the editor controls before going back, then checks that the menu is unchanged. Each section gets at most one visit during search. A matching field with the wrong previous value still stops the edit.

Each configuration verified all three edits in **28 actions** and left both floor values intact. [Earlier runs](https://github.com/maxbruk/playwright-self-heal/tree/208e42334ec307d1a2e0aa212b756624cd04bb00/readback#when-a-section-name-matches-the-wrong-field) used 32 actions. Readback now checks unexplored sections first when searching for Rate. Qwen still chose Guests first, but the shorter menu reduced its single call from 81 to 69 tokens. This is one [regression example](tests/test_sections.py) per configuration.

**[What if the field moves?](ORDERING.md)** Across 12 edits on stable menus, the new search saved 28 actions for rules. Moving the target into a previously inspected section cost 42 extra actions. Open **Route memory** in the offline explorer to compare both paths and the model’s token count for each request. [Preview a recorded comparison](evidence/search.png) or [inspect the receipts](evidence/ordering.json).

### Check a batch before opening the desktop

```powershell
Get-Content -Raw example-stale.json | docker @guest -i readback-rules:local batch --check
Get-Content -Raw example.json | docker @guest -i readback-rules:local batch --summary
```

The first command returns `{"ready": false, "requested": 3, "stale_edits": [2, 3]}` and exits with code 2. In [this fixture](example-stale.json), edit 2 expects a quantity of 14 and finds 15. Edit 3 already has the desired price, but its expected previous price is wrong. Neither counts as a verified edit.

Every batch checks all initial values before starting GTK or loading Qwen. Each target is distinct, so edit 1 could never fix the later mismatches. Here is one run of `batch --qwen` per version on that same three-edit input in the offline VM.

| Version | UI actions | Save attempts | Guest row changes | Model calls | Tokens | Output records |
| --- | ---: | ---: | ---: | ---: | ---: | --- |
| [Before](https://github.com/maxbruk/playwright-self-heal/tree/7195e9db1cb5174b6e92335275c56a97e719183f/readback) | 12 | 1 | 1 | 1 | 74 | Withheld |
| With input checks | 0 | 0 | 0 | 0 | 0 | Withheld |

Both versions exited with code 2. The earlier version saved edit 1 in a disposable copy before detecting edit 2. The new version reports both stale positions with empty receipts. This example measures avoidable work on one known conflict.

- `--check` alone checks the schema and supplied snapshot. Exit 0 means ready for rehearsal. Live checks still run during rehearsal. Malformed input or invalid flags exit with code 1.
- `--summary` runs the rehearsal and omits records, request literals and traces. It also works with `--qwen`. A successful rehearsal returns `released: true` and exits with code 0. Omit `--summary` to receive the updated records.
- A stopped rehearsal exits with code 2. `summary.status` distinguishes `stale_input`, a hold before Save (`held`), a rejected conditional write (`conflict`), an uncertain Save (`unconfirmed`) and an unexpected database change (`effect_mismatch`). Save is never retried.

`stopped_at` identifies the failed desktop edit, or is null if none failed. `not_run` lists unstarted edits. All positions start at 1. If a later edit fails, `verified` counts earlier successes in the disposable copy. The batch withholds both the replacement records and newly learned routes.

### Reproduce the model run

The model image downloads a [pinned Qwen checkpoint](https://huggingface.co/Qwen/Qwen2.5-0.5B-Instruct-GGUF/tree/9217f5db79a29953eb74d5343926648285ec7e67) at build time and checks its SHA-256. No API key or GPU is required.

```powershell
docker --context desktop-linux build -t readback:local .
Get-Content -Raw example.json | docker @guest -i readback:local batch --qwen
docker @guest readback:local bench > rerun.json
docker @guest --entrypoint python readback:local audit.py
```

`batch --qwen` loads Qwen at the first menu the rules and route memory cannot resolve. Look under `model` in the receipt for the load time, ranking time, calls and tokens.

The last command audits the checked-in evidence. To audit the fresh run, use `Get-Content -Raw rerun.json | docker @guest -i --entrypoint python readback:local -c 'import json,sys,audit; print(audit.audit(json.load(sys.stdin)))'`. To regenerate the offline report, follow [the rendering steps](REPRODUCE.md).

## What this measures

The 205-run development suite and the menu rotations use **one purpose-built GTK application**. The Mousepad transfer trial is reported separately. The desktop is real. Its records, menu variations and faults are synthetic. Each attempt gets a fresh database and process. Within a policy, memory persists in suite order. Cold and repeated examples are correlated. Several records share initial values, so the judge checks record identity and collateral changes too. Actions count clicks, focus requests and text replacements, including recovery and reopening. Latency sums wall time from the first ready screen through the controller's return. It excludes target startup, shared model initialization and the judge. Token totals include prompts. Timings will vary.

A truthful review screen and reversible navigation are assumptions. A malicious or faulty app can write something else after verification. The judge can detect that in this lab, and a post-save check cannot undo it. These results give no universal error guarantee. The controller has no general desktop access, pixel grounding, payment flow or arbitrary shell tool.

### Research lineage

[NVIDIA NOCA](https://docs.nvidia.com/noca/docs/how-it-works/agent) informed the separation of proposed actions and execution. [Set-of-Mark](https://arxiv.org/abs/2310.11441) inspired the small numbered choice set, here drawn from accessible controls. [OSWorld](https://arxiv.org/abs/2404.07972) motivated checking final application state. Readback is an independent experiment with its own tasks and scoring. No NOCA runtime or OSWorld score is involved.
