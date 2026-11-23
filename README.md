# `playwright-self-heal` — Closed-Loop AI Root Cause Analysis & Test Self-Healing Framework

[![CI Pipeline](https://img.shields.io/badge/CI-GitHub_Actions-2088FF?logo=github-actions&logoColor=white)](.github/workflows/ci.yml)
[![Python 3.11+](https://img.shields.io/badge/python-3.11%2B-3776AB?logo=python&logoColor=white)](pyproject.toml)
[![Playwright](https://img.shields.io/badge/Playwright-E2E_Automation-2EAD33?logo=playwright&logoColor=white)](https://playwright.dev/python/)
[![Pydantic v2](https://img.shields.io/badge/Pydantic-v2_Strict_Schemas-E92063?logo=pydantic&logoColor=white)](src/playwright_heal/models.py)
[![LiteLLM](https://img.shields.io/badge/LLM-Ollama_%7C_OpenAI_%7C_Claude-6B4FBB)](https://docs.litellm.ai/)
[![Mypy](https://img.shields.io/badge/types-mypy_strict-2A6DB2)](pyproject.toml)
[![Ruff](https://img.shields.io/badge/code%20style-ruff-261230?logo=ruff)](pyproject.toml)

`playwright-self-heal` (CLI commands: `playwright-heal`, `playwright-self-heal`, `playwright-auto-heal`) is a pytest-integrated Playwright failure triage and autonomous self-healing CLI built for CI pipelines.

Instead of blindly mutating selectors on every failure and risking false-green builds over production outages, `playwright-self-heal` enforces a deterministic **Defect vs. Drift Safety Gate**:

1. **Application Defects (`BACKEND_API_ERROR`, `BUSINESS_LOGIC_BUG`)**: When a same-origin HTTP 5xx error or business contract violation is captured, healing **halts immediately**. The test file stays untouched, and a reproduction-ready **Bug Report** (with secret-redacted `cURL` payloads, stack traces, and opt-in deduplicated GitHub Issue creation via `--create-github-issue`) is saved to `.heal_artifacts/bug_reports/`.
2. **UI Selector Drift & Timing Flakes (`UI_SELECTOR_DRIFT`, `FLAKY_TIMEOUT`)**: When a front-end change renames an ID or CSS class without breaking product behavior, the framework strips non-semantic DOM bloat, synthesizes a resilient locator (`[data-test=...]`, `get_by_role`, `get_by_placeholder`), verifies via Python AST that no `assert` or `expect()` contract is deleted or weakened, applies the patch, and validates the fix in a bounded isolated `pytest` re-run loop (default 3 attempts, rolling back cleanly if unresolved).

---

## Demo & Visual Walkthrough

Captured directly from a live local Ollama (`litellm`) execution against [SauceDemo](https://www.saucedemo.com):

### 1. Autonomous UI Drift Repair & Verified Unified Diff
![Self-Healing Loop and Unified Diff](docs/assets/cli_healing_diff.png)

### 2. HTTP 500 Safety Gate & Executive Summary
![Application Bug Safety Gate and Executive Summary](docs/assets/cli_app_bug_and_summary.png)

### 3. Generated Engineering Defect Report (Secret-Redacted `cURL` + Real Payload)
![Automated Defect Report with Redacted cURL](docs/assets/bug_report_preview.png)

---

## System Architecture

```mermaid
flowchart TD
    A["uv run playwright-heal run demo_tests/"] --> B["Initial Pytest + Playwright Execution"]
    B --> C{"Test Outcome?"}
    C -->|"PASSED"| D["Record Green Pass"]
    C -->|"FAILED"| E["pytest_plugin.py Failure Interceptor"]

    E --> F["Capture Raw DOM, Network 4xx/5xx Events, Console Logs & Traceback"]
    F --> G["DOMPruner (BeautifulSoup4)<br/>Strip scripts/styles/SVGs/classes -> Up to >90% Token Savings on SPAs"]
    G --> H["Persist .heal_artifacts/&lt;nodeid_hash&gt;/manifest.json"]

    H --> I["RCA Classifier (LiteLLM + Pydantic v2)<br/>FailureAnalysis Schema"]
    I --> J{"Safety Gate:<br/>analysis.is_app_bug == True?"}

    J -->|"YES: Real Product Defect<br/>(e.g., Same-Origin HTTP 5xx)"| K["HALT HEALING IMMEDIATELY<br/>Preserve Test Integrity"]
    K --> L["BugReporter<br/>Write .heal_artifacts/bug_reports/BUG_*.md<br/>+ Opt-in Deduplicated GitHub Issue"]

    J -->|"NO: UI Selector Drift / Timeout<br/>(plan.can_heal == True)"| M["Bounded Self-Healing Loop<br/>(Attempt 1..3)"]
    M --> N["Patcher (Strict AST Assertion Guard)<br/>Verify assert/expect contracts & valid AST"]
    N --> O["Apply Patch & Re-run Isolated Test<br/>pytest file.py::test_func"]
    O --> P{"Isolated Re-run Passed?"}
    P -->|"YES"| Q["Mark HEALED<br/>Render Syntax-Highlighted Unified Diff"]
    P -->|"NO (Attempts < 3)"| M
    P -->|"NO (Max Attempts Reached)"| R["Rollback Original File & Mark UNRESOLVED"]

    D --> S["Rich Terminal Summary Table & $GITHUB_STEP_SUMMARY"]
    L --> S
    Q --> S
    R --> S
```

---

## Live Benchmark Results (SauceDemo)

Measured end-to-end with `uv run playwright-heal run demo_tests/` in `litellm` mode (`4` tests, genuine `page.content()` DOM capture with zero artificial CSS inflation):

| Test Function | Initial | Final Outcome | RCA Category | DOM Reduction (Chars) | Verification Notes |
| :--- | :---: | :---: | :---: | :---: | :--- |
| `test_login_success[chromium]` | `PASSED` | `PASSED` | `CONTROL` | `—` | Standard passing control test |
| `test_inventory_add_to_cart[chromium]` | `FAILED` | `HEALED (1/3)` | `UI_SELECTOR_DRIFT` | `65.1%` (`18,592 -> 6,488`) | Replaced drifted `#..._drifted_id` with `[data-test="add-to-cart-sauce-labs-backpack"]`; ignored third-party `401` noise |
| `test_checkout_drift[chromium]` | `FAILED` | `HEALED (1/3)` | `UI_SELECTOR_DRIFT` | `87.5%` (`13,297 -> 1,666`) | Replaced 4 drifted CSS class selectors with `data-test` attributes (`firstName`, `lastName`, `postalCode`, `continue`) |
| `test_backend_failure[chromium]` | `FAILED` | `APP_BUG (BYPASSED)` | `BACKEND_API_ERROR` | `85.5%` (`13,485 -> 1,956`) | Halted healing; captured `{"error": "Internal Server Error", "code": 500}`; redacted `cookie: <REDACTED>` in `cURL` |

> **Note on DOM pruning benchmarks:** SauceDemo has a compact React DOM (`~13–18 KB`), yielding **79.35% average reduction** (`~8,816` tokens saved across 3 failures) while preserving interactive `<footer>` links and semantic `<img>` tags (`alt` / `data-test`). On typical production SPAs with inline CSS-in-JS, hydration scripts, and icon SVGs, `DOMPruner` achieves **>90–97% token reduction** (verified in `tests/test_pruner.py`).

---

## Key Engineering Highlights & Design Trade-offs

| Decision | Choice Made | Why This Approach (and Trade-off) |
| :--- | :--- | :--- |
| **Repair Strategy** | **Static AST file patching** (`patcher.py`) | Unlike runtime self-healing proxies that hide broken selectors on every CI run forever, patching `.py` source produces reviewable `unified diff` PRs and restores native Playwright execution speed (zero AI latency on subsequent green runs). |
| **DOM Representation** | **BeautifulSoup4 HTML pruning** (`pruner.py`) | Keeps explicit `data-test` / `data-testid` / `id` / `name` / `placeholder` / `alt` contracts at minimal CPU cost, unlike vision screenshots (5–10x cost, misses `data-test`) or pure Accessibility Trees (omits test IDs). Trade-off: `<canvas>` / Shadow DOM requires future Tier-2 A11y/vision fallback. |
| **Assertion Safety** | **Structural AST contract check** (`patcher.py`) | Enforces AST equality across all `assert` statements and normalized `expect(...)` matcher signatures, explicitly rejecting `assert True` tautologies, altered expected args, and catch-all targets (`body`, `html`, `*`, `div`, `span`). |
| **Failure Interception** | **Auto-registered `pytest11` plugin** (`pytest_plugin.py`) | Works on any external pytest-Playwright suite without copying `conftest.py`. Reads real HTTP response bodies in `pytest_runtest_makereport` after `page` calls exit so nothing is ever fabricated. |
| **Security & Noise** | **Prompt fencing + same-origin 5xx + secret redaction** | Wraps untrusted DOM/logs in `<untrusted_page_data>`, ignores external analytics 5xx noise, redacts `Authorization` / `Cookie` / `X-API-Key` / passwords in bug reports, and deduplicates opt-in GitHub Issues by `nodeid`. |

---

## Project Structure

```text
playwright-self-heal/
├── .github/
│   └── workflows/
│       └── ci.yml                     # Ruff, mypy, unit tests & demo benchmark ($GITHUB_STEP_SUMMARY)
├── demo_tests/                        # Live benchmark suite targeting https://www.saucedemo.com
│   ├── conftest.py                    # SauceDemo timeout configuration
│   ├── test_login_success.py          # Control test: valid login, always passes
│   ├── test_inventory_add_to_cart.py  # Broken test: obsolete/drifted button selector
│   ├── test_checkout_drift.py         # Broken test: dynamic class / text locator drift
│   └── test_backend_failure.py        # Broken test: mocked 500 Internal Server Error via page.route()
├── docs/
│   └── assets/                        # High-DPI terminal & bug report screenshots
│       ├── bug_report_preview.png
│       ├── cli_app_bug_and_summary.png
│       └── cli_healing_diff.png
├── src/
│   └── playwright_heal/
│       ├── __init__.py
│       ├── analyzer.py                # LiteLLM RCA client, prompt guardrails & heuristic fallback
│       ├── bug_reporter.py            # Secret-redacted bug reports & deduplicated GitHub Issues
│       ├── cli.py                     # Rich CLI commands (run, analyze, status, reset)
│       ├── collector.py               # Failure context extractor (logs, traceback, DOM)
│       ├── models.py                  # Pydantic v2 schemas for LLM classification & patches
│       ├── patcher.py                 # AST assertion-preserving patch generator & backup manager
│       ├── pruner.py                  # HTML/DOM sanitizer & token optimization engine
│       ├── pytest_plugin.py           # Auto-registered pytest11 plugin for failure interception
│       ├── reporter.py                # Terminal tables & $GITHUB_STEP_SUMMARY markdown
│       └── runner.py                  # Self-healing orchestrator and isolated test re-runner
├── tests/                             # Offline unit tests for the framework itself (28 tests)
│   ├── test_analyzer_and_runner.py
│   ├── test_bug_reporter.py
│   ├── test_models.py
│   ├── test_patcher.py
│   └── test_pruner.py
├── .env.example                       # 12-Factor LLM & GitHub Issue config template
├── .gitignore                         # Build and runtime artifact ignore rules
├── AGENTS.md                          # Engineering constraints & agent execution standards
├── LICENSE                            # MIT License
├── pyproject.toml                     # uv / hatchling / ruff / mypy / pytest11 configuration
└── README.md                          # Documentation & architecture guide
```

---

## Quickstart

### 1. Install Dependencies & Playwright Browser
```bash
uv sync --extra dev
uv run playwright install chromium
```

### 2. Run Static Analysis, Type Checking & Offline Unit Tests
```bash
uv run ruff check .
uv run mypy src/playwright_heal
uv run pytest tests/ -v
```

### 3. Configure Model Selection (12-Factor Layered Config)
`playwright-self-heal` never hardcodes a machine-specific LLM inside the runner. It resolves the active model via a **4-tier precedence chain**:

1. **CLI Flag (Highest Priority)**: `--model=<provider>/<model_name>`
2. **Environment Variable / `.env` file**: `PLAYWRIGHT_HEAL_MODEL` (also supported via GitHub Actions `vars.PLAYWRIGHT_HEAL_MODEL`)
3. **Local Ollama Auto-Discovery**: Defaults to `ollama/llama3.2`; if `llama3.2` is not installed locally, queries `http://127.0.0.1:11434/api/tags` and selects your first installed local Ollama model.
4. **Offline Deterministic Heuristic Fallback**: If no local Ollama daemon or cloud API key is reachable (such as in air-gapped CI runs), falls back cleanly to AST + `BeautifulSoup4` DOM and HTTP 5xx heuristics.

```bash
# Option A: Zero-config (uses PLAYWRIGHT_HEAL_MODEL or auto-discovers your local Ollama model)
uv run playwright-heal run demo_tests/

# Option B: Explicit CLI flag (Local Ollama or Cloud Provider)
uv run playwright-heal run demo_tests/ --model=ollama/llama3.2
uv run playwright-heal run demo_tests/ --model=openai/gpt-4o-mini

# Option C: Environment variable / .env file (recommended for CI/CD)
cp .env.example .env
PLAYWRIGHT_HEAL_MODEL=openai/gpt-4o-mini uv run playwright-heal run demo_tests/
```

### 4. CLI Reference (`run`, `analyze`, `status`, `reset`)

| Command / Flag | Description |
| :--- | :--- |
| `playwright-heal run [TARGET]` | Execute pytest suite (`demo_tests/` by default) with closed-loop healing & bug reporting |
| `--model <id>` | LiteLLM model identifier (overrides `PLAYWRIGHT_HEAL_MODEL`) |
| `--max-attempts <N>` | Maximum isolated healing retries per drifted test (default: `3`) |
| `--artifact-dir <PATH>` | Directory for DOM snapshots, manifests, backups, and bug reports (default: `.heal_artifacts`) |
| `--fail-on-app-bug` | Exit with status `1` if any `APP_BUG` or `UNRESOLVED` outcome occurs |
| `--create-github-issue` | Opt in to creating deduplicated GitHub Issues (`bug`, `automated-rca`) when `GITHUB_TOKEN` & `GITHUB_REPOSITORY` are set |
| `playwright-heal status` | Print last run tables and list generated defect reports |
| `playwright-heal analyze` | Re-run RCA classification on saved `.heal_artifacts/*/manifest.json` files without launching a browser |
| `playwright-heal reset [TARGET]` | Restore patched test files from `.heal_artifacts/backups/` using `backup_index.json` |
