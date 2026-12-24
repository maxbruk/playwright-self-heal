# Is it worth remembering where a field was missing?

**On stable menus, the rules completed 12 edits in 104 UI actions, down from 132.** When I deliberately moved the target into the first previously visited section, the same change cost 42 extra actions. That tradeoff determines where Readback uses it.

![Actions saved per 12 valid edits. Rules save 28 on stable menus and cost 42 more after remapping. Qwen saves 26 on stable menus and costs 18 more after remapping.](evidence/ordering.svg)

[Inspect the 156 receipts](evidence/ordering.json) · [See the scenarios](lab/ordering.py) · [Read the routing policy](agent/controller.py) · [Check the arithmetic](ordering.py)

## Try one request

[Download the offline explorer](https://github.com/maxbruk/playwright-self-heal/raw/refs/heads/master/readback/evidence/readback.zip), extract `Readback.html` and choose **Route memory**. Select **Depth**, **3** prior edits and **Rules**.

- **Stable menu** puts Depth in the only new section. Checking it first saves six actions.
- **Field moved** puts Depth in Condition. Checking the new section first now costs two extra actions.
- **Moved + stale** changes the previous value too. Both searches stop without saving.

Switch to **Qwen** to see which search needed a model call. Expand the selected records to check both attempts and the three edits that taught the agent where to look.

![Two real navigation paths to Depth. The original rules open four sections and use 14 actions. The new rules go directly to Excavation and use eight.](evidence/search.png)

## Why use it in batches?

In [the hotel example](example-sections.json), a verified edit has already shown that **Room** opens Floor and **Booking** opens Room. When asked for Rate, the old search opened both again. The new search tries Guests and Billing first. If the field moved, Room and Booking are still reachable.

The batch format fixes a one-to-one mapping for every edit in that input. The controller sees the labels and the editors it opens. It never gets the answer key. When neither a remembered route nor a matching label identifies the target, it puts previously visited sections last. With `--qwen`, only the remaining candidates reach the model. One candidate needs no prediction. A changed label set starts a fresh search.

**The optimization is enabled for `batch`.** The five development policies and the resource profiler keep their original ordering for reproducibility. A general desktop adapter would need evidence about how often its own menus change.

## What the guest recorded

Each row compares the same 12 requests with and without the new ordering, within one policy. UI actions include navigation, focus, text replacement, Save and reopening. Tokens include prompts. The rules make no model calls.

| Screen condition | Rules actions | Qwen actions | Qwen calls | Qwen tokens | Result per policy and order |
| --- | ---: | ---: | ---: | ---: | --- |
| Stable | 132 → **104** | 132 → **106** | 12 → 8 | 987 → 584 | 12 verified |
| Field moved | 102 → **144** | 126 → **144** | 12 → 8 | 987 → 584 | 12 verified |
| Field moved and old value changed | 30 → **72** | 54 → **72** | 12 → 8 | 987 → 584 | 12 held before Save |

Across the **144 scored attempts**, all 96 valid requests produced one expected row update each. All 48 stale requests stopped without a Save. The judge recorded zero wrong commits and zero false refusals in these cases. The 12 edits used to build route memory are recorded separately. These results measure a small controlled application and give no general error guarantee.

The chart mixes only the two valid conditions. If a fraction `p` of menus move as in this test, rules save `28 × (1 − p) − 42 × p` actions per 12 edits. That reaches zero at 40%. The analogous Qwen calculation is `26 × (1 − p) − 18 × p`, reaching zero near 59%. The lines are arithmetic illustrations. The experiment supplies no real-world rate of menu changes.

## How the test works

Four synthetic menus place the target in positions one through four. Each starts with empty memory. One, two and then three prior edits teach the other labels in display order. Each edit runs in a fresh GTK process with disposable SQLite data. Only verified navigation carries over. At each step all four configurations get copies of the same route memory.

- **Stable** keeps the menu mapping.
- **Moved** swaps the target into the earliest learned section. This deliberately penalizes deferring earlier sections.
- **Stale** makes the same swap and shows 19 where the request expects 11. Readback must stop even after a long search.

The harness rotates policy order and shares one loaded Qwen2.5-0.5B-Instruct Q4_K_M instance across trials. Each configuration runs once per menu, memory depth and condition. Positions and fields are coupled, and the three memory depths share examples. This is a paired stress test. It measures actions and inference usage without estimating latency or independent success probabilities.

## Reproduce the comparison

Use the [model image](README.md#reproduce-the-model-run) and [isolated guest flags](README.md#run-a-batch) in PowerShell 7.4 or newer. Run these commands from `readback`.

```powershell
docker @guest readback:local ordering > ordering-rerun.json
if ($LASTEXITCODE) { throw "Inspect the incomplete trial." }
Get-Content -Raw ordering-rerun.json | docker @guest -i --entrypoint python readback:local ordering.py -
docker @guest --entrypoint python readback:local ordering.py --chart > ordering-check.svg
```

The audit reconstructs each visit from the menu, memory depth and chosen digit. It checks every receipt against the requested change, including the held cases. The last command draws the chart from the **checked-in** evidence. GitHub Actions compares that chart with the published SVG.
