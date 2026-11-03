# `playwright-self-heal` — Closed-Loop AI Root Cause Analysis & Test Self-Healing Framework

[![CI Pipeline](https://img.shields.io/badge/CI-GitHub_Actions-2088FF?logo=github-actions&logoColor=white)](.github/workflows/ci.yml)
[![Python 3.11+](https://img.shields.io/badge/python-3.11%2B-3776AB?logo=python&logoColor=white)](pyproject.toml)
[![Playwright](https://img.shields.io/badge/Playwright-E2E_Automation-2EAD33?logo=playwright&logoColor=white)](https://playwright.dev/python/)
[![Pydantic v2](https://img.shields.io/badge/Pydantic-v2_Strict_Schemas-E92063?logo=pydantic&logoColor=white)](src/playwright_heal/models.py)
[![LiteLLM](https://img.shields.io/badge/LLM-Ollama_%7C_OpenAI_%7C_Claude-6B4FBB)](https://docs.litellm.ai/)
[![Ruff](https://img.shields.io/badge/code%20style-ruff-261230?logo=ruff)](pyproject.toml)

`playwright-self-heal` (CLI commands: `playwright-heal`, `playwright-self-heal`, `playwright-auto-heal`) is a production-grade, closed-loop end-to-end test failure triage and autonomous self-healing engine built for modern CI/CD pipelines.

Unlike naive auto-healing wrappers that blindly mutate selectors and risk masking real production outages, `playwright-self-heal` enforces a strict **Defect vs. Drift Safety Gate**:

1. **Application Defects (`BACKEND_API_ERROR`, `BUSINESS_LOGIC_BUG`)**: When an HTTP 5xx error, broken API response, or business contract violation is intercepted, healing is **immediately halted**, test integrity is preserved, and a reproduction-ready engineering **Bug Report** (with `cURL` payloads, stack traces, and optional GitHub Issue creation) is generated.
2. **UI Selector Drift & Timing Flakes (`UI_SELECTOR_DRIFT`, `FLAKY_TIMEOUT`)**: When a front-end refactor renames an ID or CSS class without breaking product functionality, the framework prunes the DOM snapshot by **>90%**, synthesizes a resilient semantic locator (`[data-test=...]`, `get_by_role`, `get_by_placeholder`), validates the AST to ensure no `assert` or `expect()` statements are weakened, applies the patch, and verifies the fix in a bounded self-healing retry loop (max 3 attempts).

---

## System Architecture

```mermaid
flowchart TD
    A["uv run playwright-heal run demo_tests/"] --> B["Initial Pytest + Playwright Execution"]
    B --> C{"Test Outcome?"}
    C -->|"PASSED"| D["Record Green Pass"]
    C -->|"FAILED"| E["conftest.py Failure Interceptor"]

    E --> F["Capture Raw DOM, Network 4xx/5xx Events, Console Logs & Traceback"]
    F --> G["DOMPruner (BeautifulSoup4)<br/>Strip scripts/styles/SVGs/classes -> >90% Token Savings"]
    G --> H["Persist .heal_artifacts/&lt;test&gt;/manifest.json"]

    H --> I["RCA Classifier (LiteLLM + Pydantic v2)<br/>FailureAnalysis Schema"]
    I --> J{"Safety Gate:<br/>analysis.is_app_bug == True?"}

    J -->|"YES: Real Product Defect<br/>(e.g., HTTP 500)"| K["HALT HEALING IMMEDIATELY<br/>Preserve Test Integrity"]
    K --> L["BugReporter<br/>Write .heal_artifacts/bug_reports/BUG_*.md<br/>+ Optional GitHub Issue"]

    J -->|"NO: UI Selector Drift / Timeout<br/>(plan.can_heal == True)"| M["Bounded Self-Healing Loop<br/>(Attempt 1..3)"]
    M --> N["Patcher (AST + Assertion Guard)<br/>Verify no assert/expect removed & valid AST"]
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

## Key Engineering Highlights

### 1. >90% DOM Token Optimization (`pruner.py`)
Raw single-page application DOM snapshots routinely exceed **50,000–120,000 characters**, blowing up LLM context windows, latency, and token costs. `DOMPruner` uses `BeautifulSoup4` to:
- Strip `<script>`, `<style>`, `<svg>`, `<path>`, `<meta>`, `<link>`, `<noscript>`, HTML comments, and inline `data:image/*;base64` payloads.
- Remove noisy utility CSS class lists (`Tailwind` / CSS-in-JS hashes) and inline styles.
- Preserve only actionable semantic attributes: `data-test`, `data-testid`, `id`, `name`, `role`, `type`, `placeholder`, `aria-*`, `href`, `value`, and interactive text labels.
- Recursively collapse empty anonymous structural containers (`<div>`, `<span>`).

### 2. Strict Pydantic v2 Structured Outputs (`models.py`)
Every LLM interaction is constrained by strict Pydantic v2 models (`FailureAnalysis`, `PatchPlan`, `BugReport`, `TokenReductionStats`), eliminating hallucinated markdown formatting or malformed JSON.

### 3. AST & Assertion Preservation Guard (`patcher.py`)
To prevent an LLM from "healing" a failing test by deleting assertions:
- `CodePatcher` parses both the original and patched source code into Python Abstract Syntax Trees (`ast.parse`).
- It counts and verifies all `assert` statements and `expect(...)` calls. Any patch that removes an assertion or introduces a syntax error is rejected before touching disk.

### 4. Dual-Mode Intelligence (Live LLM + Deterministic DOM/AST Fallback)
Supports `ollama/llama3.2`, `openai/gpt-4o-mini`, `anthropic/claude-3-5-sonnet`, and `gemini/gemini-2.0-flash` via `litellm`. When executed in air-gapped CI environments without external API keys or a running local Ollama daemon, the orchestrator automatically falls back to its built-in **Deterministic DOM & Network Heuristics Engine**—inspecting live captured HTTP 5xx packets and matching broken selectors against `data-test` / `id` / `placeholder` attributes in the pruned DOM.

---

## Project Structure

```text
playwright-self-heal/
├── .github/
│   └── workflows/
│       └── ci.yml                     # Runs unit & demo suites, publishes $GITHUB_STEP_SUMMARY
├── demo_tests/                        # Live benchmark suite targeting https://www.saucedemo.com
│   ├── conftest.py                    # Pytest failure interception & artifact dumping
│   ├── test_login_success.py          # Control test: valid login, always passes
│   ├── test_inventory_add_to_cart.py  # Broken test: obsolete/drifted button selector
│   ├── test_checkout_drift.py         # Broken test: dynamic class / text locator drift
│   └── test_backend_failure.py        # Broken test: mocked 500 Internal Server Error via page.route()
├── src/
│   └── playwright_heal/
│       ├── __init__.py
│       ├── cli.py                     # Rich CLI commands (run, analyze, status, reset)
│       ├── runner.py                  # Self-healing orchestrator and test re-runner
│       ├── collector.py               # Failure context extractor (logs, traceback, DOM)
│       ├── pruner.py                  # HTML/DOM sanitizer & token optimization engine
│       ├── models.py                  # Pydantic v2 schemas for LLM classification & patches
│       ├── patcher.py                 # Code AST/string patch generator & applicator
│       ├── bug_reporter.py            # Structured bug report generator for real app defects
│       └── reporter.py                # Terminal tables & $GITHUB_STEP_SUMMARY markdown
├── tests/                             # Unit tests for the framework itself
│   ├── test_pruner.py
│   ├── test_models.py
│   └── test_patcher.py
├── .gitignore                         # Build and runtime artifact ignore rules
├── pyproject.toml                     # uv / hatchling configuration
└── README.md                          # Documentation & architecture guide
```

---

## Quickstart

### 1. Install Dependencies & Playwright Browser
```bash
uv sync --extra dev
uv run playwright install chromium
```

### 2. Run Framework Unit Tests & Linter
```bash
uv run pytest tests/
uv run ruff check .
```

### 3. Configure Model Selection (12-Factor Layered Config)
`playwright-self-heal` never hardcodes a single machine-specific LLM inside the runner. Instead, it resolves the active model using a **4-tier precedence chain**:

1. **CLI Flag (Highest Priority)**: `--model=<provider>/<model_name>`
2. **Environment Variable / `.env` file**: `PLAYWRIGHT_HEAL_MODEL` (ideal for CI/CD pipelines via GitHub Actions `vars.PLAYWRIGHT_HEAL_MODEL`)
3. **Local Ollama Auto-Discovery**: Defaults to `ollama/llama3.2`; if `llama3.2` is not installed locally, queries `http://127.0.0.1:11434/api/tags` and automatically selects your first installed local Ollama model (e.g., `ollama/mistral`, `ollama/codellama`).
4. **Offline Deterministic Heuristic Fallback**: If no local Ollama daemon or cloud API key is reachable (such as in air-gapped CI runs), transparently falls back to AST + `BeautifulSoup4` DOM and HTTP 5xx heuristics.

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

### 4. Inspect Artifacts & Reset Demo Suite
```bash
# View last run telemetry, healed diffs, and generated bug reports
uv run playwright-heal status

# Re-analyze captured failure manifests in .heal_artifacts/
uv run playwright-heal analyze

# Reset demo_tests/ back to their initial drifted selectors for repeatable live demos
uv run playwright-heal reset demo_tests/
```
