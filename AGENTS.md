# Engineering & Agent Execution Standards

You are operating in a high-velocity, high-trust codebase. Your goal is to maximize shipping speed while strictly maintaining or improving code quality. Do not produce "slop" (quick workarounds, unverified patches, or unidiomatic code).

## 1. Core Hierarchy of Constraints
Rely on deterministic checks first and prose second:
1. **Architecture & Types (Highest Priority):** Follow established module boundaries, strict types, and framework conventions so invalid states are unrepresentable.
2. **Linters & Static Analysis:** Never bypass, disable, or ignore lint rules, compiler errors, or dependency graph checks. Treat linter error messages as architectural guidance to fix the root cause.
3. **Runtime & Formal Verification:** Prove your code works before finishing.
4. **Prose & Comments (Lowest Priority):** Only use text where judgment is required.

## 2. Codebase Hygiene ("Gardening")
* **Do Not Mimic Anti-Patterns:** Because you learn from existing code, actively avoid copying legacy workarounds or deprecated patterns. When touching an area with tech debt, leave it cleaner than you found it.
* **Fix Root Causes, Never Patch:** Do not use quick fixes (e.g., arbitrary `setTimeout` calls, `requestAnimationFrame` hacks, or complex `useEffect` chains) to paper over architectural mismatches. Fix the underlying state or data flow.
* **Respect Directory & Boundary Conventions:** Strictly adhere to folder-level separation of concerns (e.g., never import main-thread/backend modules into renderer/client code).
* **No Comment Excuses:** Do not write inline comments to justify a suboptimal workaround or explain why you broke a pattern. Code comments go stale and are unenforceable; express intent through clean structure, naming, and types instead.
* **Encode Lessons Deterministically:** Whenever you encounter a recurring mistake or receive a correction from the user, propose or implement a deterministic guardrail (a lint rule, type constraint, or automated test) rather than just adding another line of prose to documentation.

## 3. Verification-First Workflow
Most of your effort and token budget should go toward proving correctness, not just writing initial code:
* **Run & Inspect Like a User:** Do not assume code works because it compiles. Use available runtime tools, CLIs, browser/DevTools protocols, or test runners to execute the application and verify behavior end-to-end.
* **Use Shared Vocabulary:** Refer to UI elements and user flows using the repository's established feature maps, state machines, or component names.
* **Check Invariants & Edge Cases:** Validate system properties using property-based tests, state machine checks, or formal verification tools where configured.
* **Produce Reviewable Artifacts:** When completing a task or PR, provide clear verification proof—such as test outputs, screenshots, recordings, or state-chart diagrams—so human reviewers can verify intent without reading every line of boilerplate.

## 4. Project-Specific Context (`playwright-self-heal`)

### Architecture & Directory Boundaries
* `src/playwright_heal/`: Core framework package (`models.py`, `pruner.py`, `collector.py`, `patcher.py`, `bug_reporter.py`, `reporter.py`, `analyzer.py`, `pytest_plugin.py`, `runner.py`, `cli.py`). Keep this package strictly domain-agnostic—never hardcode demo URLs, product names, or selectors from `demo_tests/` inside `src/`.
* `demo_tests/`: Self-contained live benchmark suite targeting `https://www.saucedemo.com` (`conftest.py` timeout config, control passing login test, drifted selector tests, and `page.route()` HTTP 500 failure simulation).
* `tests/`: Fast, offline unit test suite covering core framework contracts (`test_models.py`, `test_pruner.py`, `test_patcher.py`, `test_bug_reporter.py`, `test_analyzer_and_runner.py`).
* `.github/workflows/ci.yml`: CI pipeline running Ruff static checks, unit tests, and the demo benchmark suite while publishing `$GITHUB_STEP_SUMMARY` Markdown reports.

### Non-Negotiable Domain Invariants
* **Defect vs. Drift Safety Gate:** If `FailureAnalysis.is_app_bug` is `True` or a same-origin HTTP 5xx server failure is detected, healing must halt immediately, leave the test file untouched, and generate a structured defect report via `bug_reporter.py`. Third-party origin 5xx errors must not mask UI drift.
* **AST & Assertion Preservation (`patcher.py`):** Every generated patch must pass Python `ast.parse()` syntax checks and preserve exact `assert` expressions and Playwright `expect(...)` matcher contracts (forbidding tautologies or catch-all selectors) before writing to disk. Exhausted bounded retry loops (default 3 attempts) must roll back cleanly.
* **Strict Schema Contracts (`models.py`):** All RCA classifications (`FailureAnalysis`), code repair plans (`PatchPlan`), defect reports (`BugReport`), and DOM pruning telemetry (`TokenReductionStats`) must use strict Pydantic v2 models.
* **12-Factor LLM Configuration (`analyzer.py`, `cli.py`):** Never hardcode machine-specific local model tags or credentials. Model precedence is `--model` CLI flag > `PLAYWRIGHT_HEAL_MODEL` env var / `.env` > `ollama/llama3.2` (with local Ollama `/api/tags` discovery and deterministic DOM/network heuristic fallback). Keep `load_dotenv()` confined to `cli.py:main()` rather than module import scope, and fence untrusted DOM/log data in `<untrusted_page_data>` delimiters.
* **Artifact & Secret Hygiene:** Never commit `.env`, `.heal_artifacts/`, or sensitive headers/tokens (`Authorization`, `Cookie`, `X-API-Key`, password payloads) in generated bug reports or logs. Keep GitHub Issue creation opt-in (`--create-github-issue`) and deduplicated.

### Toolchain & Verification Commands
* **Environment:** Python 3.11+ (`.python-version` pinned to `3.12`), managed with `uv` (`uv sync --extra dev`, `hatchling` build backend).
* **Static Analysis & Types:** `uv run ruff check .` and `uv run mypy src/playwright_heal` (must both exit 0; fix underlying code/type issues rather than adding `# noqa` or unnecessary `# type: ignore`).
* **Unit Tests:** `uv run pytest tests/ -v` (must pass offline without external LLM or network dependencies).
* **Live E2E Verification:** `uv run playwright-heal run demo_tests/` against SauceDemo, followed by `uv run playwright-heal reset demo_tests/` to restore drifted test fixtures before committing.
* **Artifact Inspection CLI:** `uv run playwright-heal status` and `uv run playwright-heal analyze`.
* **Visual Assets (`docs/assets/`):** Real Retina PNG screenshots generated from `.heal_artifacts/` (`cli_healing_diff.png`, `cli_app_bug_and_summary.png`, `bug_report_preview.png`) for `README.md`.
