# Playwright Self-Heal

[![Playwright Self-Heal CI](https://github.com/maxbruk/playwright-self-heal/actions/workflows/ci.yml/badge.svg?branch=master)](https://github.com/maxbruk/playwright-self-heal/actions/workflows/ci.yml) · [Download the interactive report](https://github.com/maxbruk/playwright-self-heal/raw/refs/heads/master/docs/assets/browser-and-desktop.zip) · [Inspect the evidence](benchmarks/field) · [See a real patch](#inspect-the-output) · [Read the guardrails](src/playwright_heal/patcher.py)

**When should an AI agent refuse to fix a failing test?** This Python CLI uses browser evidence to distinguish broken selectors from product defects. A model can propose a locator change. The runner checks the code, reruns the exact pytest case and keeps the change only after a pass.

## Three local models, 48 browser failures and eight desktop tasks

![A matrix of browser cases verified by Chromium. Inkling led with 41 of 48. On a separate VM desktop, Qwen4 and OCR rules both completed seven of eight tasks.](docs/assets/field.svg)

**A plausible button can still be wrong.** In the cinema test, the rules and Qwen4 chose “Reserve parking” when the user needed two seats. Gemma clicked the right button. The rules chose the right action 40 times, but only 27 outcomes held up in the browser.

[**Download the interactive report**](https://github.com/maxbruk/playwright-self-heal/raw/refs/heads/master/docs/assets/browser-and-desktop.zip) · [Read the method](benchmarks/field) · [Browse the failures](benchmarks/field/data/observations.json) · [Check the scores](benchmarks/field/score.py)

Extract the ZIP and open the HTML file. Select any of the 48 controlled failures, compare model decisions or step through the recorded guest desktop. The report works offline. All three models ran locally through Basalt on one RTX 5070 Ti.

<details>
<summary>See how two agents handled the same inventory change</summary>

![Qwen4 clicks the numeric input for Cobalt in the guest application before typing 37 and saving.](docs/assets/desktop-replay.png)

In task D03, Qwen4 clicked the number field and saved 37. Inkling clicked above the field, tried to type 37 and saved the unchanged value of 10. The grader checks the record after Save. These eight tasks use one purpose-built Linux app in a network-disabled guest container inside a WSL2 VM. [Replay all 149 actions without a GPU](benchmarks/field/README.md#replay-saved-desktop-actions-without-a-model) to check the 181 screenshots and the records the app saved.

</details>

## From a missed field to a verified desktop edit

[**Readback**](readback) grew out of that failed inventory edit. It uses the Linux accessibility tree to check the selected record and field, reviews the draft and reopens the saved record. A 0.5B model can suggest a menu with one generated token. An independent judge checks the entire SQLite database.

![Readback compares five navigation strategies on one native GTK app. Rules and Qwen with memory each completed 31 of 41 tasks.](readback/evidence/overview.png)

**The model saved ten desktop actions. Rules finished 1.9 seconds sooner.** Both completed 31 tasks, held nine before Save and marked one dropped Save as unconfirmed. No incorrect writes appeared in the 205 attempts across all five policies. These are controlled cases in a single app.

[**A later test caught an error the original benchmark missed.**](readback/SCOPE.md) A preselected checkbox let one Save change three records. In the new study, the updated controller stopped all 12 bulk edits across both policies. It also declined two safe edits.

[**Download nine desktop studies**](https://github.com/maxbruk/playwright-self-heal/raw/refs/heads/master/readback/evidence/readback.zip) · [Compare peak driver memory](readback/COSTS.md) · [Inspect the controller](readback/agent/controller.py) · [Run the VM demo](readback#run-a-batch)

Open `Readback.html` from the extracted ZIP. Choose **Review scope** to inspect the extra writes, **CPU cost** for the resource measurements or **Text editor** for the stock Mousepad trial. [Browse the studies on GitHub](readback#explore-the-evidence). In [Route memory](readback/ORDERING.md#try-one-request), move the same field to another section and see why a six-action saving turns into two extra clicks.

## Try the browser loop locally

Use Python 3.11+ and [uv](https://docs.astral.sh/uv/). These commands install Chromium and run four cases in a temporary directory. No API key, external storefront or local model is required for the cases.

```sh
uv sync --frozen --extra dev
uv run playwright install chromium
uv run pytest benchmarks/ -s
```

The [browser benchmark](benchmarks/test_browser_contract.py) checks a passing control, a renamed button, a 503 and a more subtle case. A broken locator initially hides a server error. When the retry exposes the 500, the runner restores the test, keeps the earlier verified repair in the same file and writes a defect report.

## Evaluate the classifier

Run the same [eight labeled cases](benchmarks/evaluate.py) with deterministic rules or an installed Ollama model. The model run is optional.

```sh
uv run python benchmarks/evaluate.py --output .heal_artifacts/baseline.json
uv run python benchmarks/evaluate.py --model ollama/llama3.2 --output .heal_artifacts/model.json
```

The evaluator scores the final diagnosis and the decision to stop, including the same-origin error checks. Its JSON reports missed defects, false alarms, the inference source and the model tag used for each model response. It exits nonzero if a decision is wrong or a requested model falls back to heuristics.

For a reproducible comparison, specify the installed Ollama tag. An untagged name matches the default `:latest` tag. Only `--model ollama/auto` selects the first installed model. A missing tag falls back to local rules.

| Controlled evidence | Expected decision |
| --- | --- |
| Renamed button, with or without an unrelated analytics failure | Investigate selector drift |
| Same-origin HTTP 5xx, including an explicit default HTTPS port | Stop and report a backend defect |
| Disabled button with the original ID | Classify a timeout |
| An asserted total differs from the rendered value | Preserve the assertion and report the failure |

The local rules matched all eight fixtures in the [recorded baseline](benchmarks/baseline.json). This small regression suite tests known decisions. Generalization to other apps and model quality require separate evaluation.

## How a repair earns a pass

1. **Capture** · The [pytest plugin](src/playwright_heal/pytest_plugin.py) records the failing node, DOM, console messages and HTTP errors.
2. **Classify** · [LiteLLM and the fallback analyzer](src/playwright_heal/analyzer.py) produce a [Pydantic diagnosis](src/playwright_heal/models.py). Same-origin 5xx evidence overrides an optimistic model response. An unrelated analytics 5xx alone does not stop repair.
3. **Constrain the edit** · The [patcher](src/playwright_heal/patcher.py) parses both versions with Python’s AST. It rejects ambiguous snippets, changed actions, altered assertions and edits outside supported literal locator calls. The runner binds the file path to the failing test.
4. **Verify** · The [runner](src/playwright_heal/runner.py) requires an explicit pass for the same pytest node. It rolls back on exhaustion or a newly discovered defect. The default limit is three attempts.

An AST check cannot establish that two controls have the same business meaning. Review the diff and rerun the surrounding suite before merging a repair.

## Inspect the output

![A four-test SauceDemo run. Login passed. Two tests were repaired in one retry each. The injected HTTP 500 produced a defect report. DOM context fell from 45,332 to 10,110 characters.](docs/assets/benchmark.svg)

This [four-test demo](demo_tests) ran against SauceDemo with local heuristics. The chart measures HTML characters before and after [DOM pruning](src/playwright_heal/pruner.py). It makes no claim about model accuracy or billed tokens. The outage comes from an [intercepted HTTP response](demo_tests/test_backend_failure.py).

The screenshots below come from an earlier local Ollama run. The chart above uses the reproducible heuristic run.

![Terminal diff showing the old cart selector and the verified replacement](docs/assets/cli_healing_diff.png)

<details>
<summary>See the halted repair and generated bug report</summary>

![HTTP 500 classification and terminal summary](docs/assets/cli_app_bug_and_summary.png)

![Generated report with redacted request headers and a reproduction command](docs/assets/bug_report_preview.png)

</details>

## Run the live demo

Use a clean checkout. Successful repairs edit the test files. The last command restores the saved originals and can overwrite subsequent manual edits.

```sh
uv run playwright-heal run demo_tests/ --model heuristic
uv run python benchmarks/check_demo.py
uv run playwright-heal status
uv run playwright-heal analyze --model heuristic
uv run playwright-heal reset demo_tests/
```

[CI](.github/workflows/ci.yml) checks the exact expected outcomes, including the deliberately injected failure. For your own suite, use `uv run playwright-heal run tests/ --fail-on-app-bug` to return a failing exit status on product defects or unresolved tests.

| Setting | Behavior |
| --- | --- |
| `--model heuristic` | Skip model discovery and use local rules |
| `--model <provider>/<model>` | Override `PLAYWRIGHT_HEAL_MODEL` and the default local Ollama configuration |
| `--max-attempts N` | Bound isolated retries |
| `--artifact-dir PATH` | Separate runs, source backups and reports from the default `.heal_artifacts/` |
| `--create-github-issue` | Opt in to issue creation using configured GitHub credentials |

Use [the environment template](.env.example) for local configuration. The runner masks common credential fields in captured network events. Raw DOM, test source and traces can still contain sensitive data. Keep artifacts private and review what a configured provider will receive.

For development run `uv run ruff check .`, `uv run mypy src/playwright_heal` and `uv run pytest tests/`.

[Max Bruk](https://github.com/maxbruk) · [MIT license](LICENSE)
