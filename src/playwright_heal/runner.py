"""Closed-loop self-healing orchestrator, LLM RCA client, and isolated pytest re-runner."""

from __future__ import annotations

import json
import logging
import os
import re
import subprocess
import sys
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal

import httpx
import litellm
from bs4 import BeautifulSoup, Tag
from rich.progress import BarColumn, Progress, SpinnerColumn, TextColumn, TimeElapsedColumn

from playwright_heal.bug_reporter import BugReportGenerator
from playwright_heal.collector import DEFAULT_ARTIFACT_ROOT, FailureCollector
from playwright_heal.models import (
    BugReport,
    FailureAnalysis,
    FailureCategory,
    FailureManifest,
    PatchPlan,
    SuiteSummary,
    TestHealingOutcome,
)
from playwright_heal.patcher import CodePatcher, PatchValidationError
from playwright_heal.reporter import HealingReporter

logger = logging.getLogger(__name__)

# Silence verbose LiteLLM debug banners in CLI output
litellm.suppress_debug_info = True

DEFAULT_MODEL = "ollama/llama3.2"


def resolve_configured_model(cli_model: str | None = None) -> str:
    """Resolve model name using 12-Factor precedence: CLI flag -> PLAYWRIGHT_HEAL_MODEL env -> default."""
    candidate = (cli_model or os.environ.get("PLAYWRIGHT_HEAL_MODEL", "") or DEFAULT_MODEL).strip()
    if "/" not in candidate and not candidate.startswith(("gpt-", "claude-", "gemini-")):
        return f"ollama/{candidate}"
    return candidate

TOKEN_SPLIT_RE = re.compile(r"[a-zA-Z0-9]+")
LOCATOR_LINE_RE = re.compile(
    r"""(?P<prefix>page\.locator\()(?P<quote>['"])(?P<selector>[^'"]+)(?P=quote)(?P<suffix>\))"""
)
STOPWORDS = frozenset(
    {
        "drifted",
        "legacy",
        "old",
        "obsolete",
        "broken",
        "v1",
        "v2",
        "btn",
        "button",
        "input",
        "field",
        "id",
        "class",
        "selector",
        "checkout",
    }
)


def _camel_and_kebab_tokens(text: str) -> set[str]:
    """Split camelCase, snake_case, and kebab-case strings into lowercase semantic tokens."""
    expanded = re.sub(r"([a-z0-9])([A-Z])", r"\1_\2", text)
    raw_tokens = {tok.lower() for tok in TOKEN_SPLIT_RE.findall(expanded) if len(tok) > 1}
    meaningful = raw_tokens - STOPWORDS
    return meaningful if meaningful else raw_tokens


class LLMRootCauseEngine:
    """Performs structured Root Cause Analysis and Patch Generation using LiteLLM + DOM heuristics."""

    def __init__(self, model_name: str | None = None) -> None:
        self.model_name = resolve_configured_model(model_name)
        self._resolved_model: str | None = None
        self.last_inference_source: str = "heuristic"

    def _resolve_active_model(self) -> str | None:
        """Verify provider reachability, match installed Ollama tag, or auto-discover local model."""
        if self._resolved_model is not None:
            return self._resolved_model or None

        model_lower = self.model_name.lower()
        if model_lower.startswith("ollama/"):
            base_url = (
                os.environ.get("OLLAMA_API_BASE", "").strip() or "http://127.0.0.1:11434"
            ).rstrip("/")
            requested_tag = self.model_name.split("/", 1)[1].lower()
            try:
                with httpx.Client(timeout=1.5) as client:
                    resp = client.get(f"{base_url}/api/tags")
                    if resp.status_code != 200:
                        self._resolved_model = ""
                        return None
                    models_data = resp.json().get("models", [])
                    installed_names: list[str] = [
                        str(m.get("name", "")) for m in models_data if m.get("name")
                    ]
                    if not installed_names:
                        self._resolved_model = ""
                        return None

                    # 1. Exact or base-tag match (case-insensitive)
                    for name in installed_names:
                        if (
                            name.lower() == requested_tag
                            or name.lower().split(":")[0] == requested_tag.split(":")[0]
                        ):
                            self._resolved_model = f"ollama/{name}"
                            return self._resolved_model

                    # 2. If default `ollama/llama3.2` or `ollama/auto` was requested, auto-discover first installed local model
                    if requested_tag in {"auto", "llama3.2", "llama3.2:latest"}:
                        self._resolved_model = f"ollama/{installed_names[0]}"
                        return self._resolved_model

                    self._resolved_model = ""
                    return None
            except Exception:
                self._resolved_model = ""
                return None

        if model_lower.startswith(("openai/", "gpt-")):
            ok = bool(os.environ.get("OPENAI_API_KEY", "").strip())
            self._resolved_model = self.model_name if ok else ""
            return self._resolved_model or None
        if model_lower.startswith(("anthropic/", "claude-")):
            ok = bool(os.environ.get("ANTHROPIC_API_KEY", "").strip())
            self._resolved_model = self.model_name if ok else ""
            return self._resolved_model or None
        if model_lower.startswith(("gemini/", "vertex_ai/")):
            ok = bool(
                os.environ.get("GEMINI_API_KEY", "").strip()
                or os.environ.get("GOOGLE_API_KEY", "").strip()
            )
            self._resolved_model = self.model_name if ok else ""
            return self._resolved_model or None

        self._resolved_model = ""
        return None

    def _call_litellm_json(self, system_prompt: str, user_prompt: str) -> dict[str, Any] | None:
        """Invoke litellm.completion and parse JSON response dictionary."""
        active_model = self._resolve_active_model()
        if not active_model:
            self.last_inference_source = "heuristic-fallback"
            return None

        try:
            kwargs: dict[str, Any] = {
                "model": active_model,
                "messages": [
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": user_prompt},
                ],
                "temperature": 0.0,
                "timeout": 90.0,
                "response_format": {"type": "json_object"},
            }
            if active_model.startswith("ollama/"):
                kwargs["format"] = "json"
                kwargs["api_base"] = (
                    os.environ.get("OLLAMA_API_BASE", "").strip() or "http://127.0.0.1:11434"
                ).rstrip("/")

            response = litellm.completion(**kwargs)
            content = response.choices[0].message.content
            if not content:
                return None
            cleaned = content.strip()
            # Strip <think>...</think> reasoning blocks emitted by reasoning models
            cleaned = re.sub(r"<think>.*?</think>", "", cleaned, flags=re.DOTALL).strip()
            if cleaned.startswith("```"):
                cleaned = re.sub(r"^```(?:json)?\s*|\s*```$", "", cleaned, flags=re.DOTALL).strip()
            start_brace = cleaned.find("{")
            end_brace = cleaned.rfind("}")
            if start_brace != -1 and end_brace != -1 and end_brace > start_brace:
                cleaned = cleaned[start_brace : end_brace + 1]
            parsed = json.loads(cleaned)
            if isinstance(parsed, dict):
                self.last_inference_source = f"litellm ({active_model})"
                return parsed
            return None
        except Exception as exc:
            logger.debug("LiteLLM call fell back to deterministic analyzer: %s", exc)
            self.last_inference_source = "heuristic-fallback"
            return None

    @staticmethod
    def _selector_exists_in_dom(soup: BeautifulSoup, css_selector: str) -> bool:
        """Check whether a CSS selector resolves to at least one element in the pruned DOM."""
        try:
            return soup.select_one(css_selector) is not None
        except Exception:
            return False

    @staticmethod
    def _find_best_dom_element(soup: BeautifulSoup, broken_selector: str) -> tuple[Tag | None, str | None]:
        """Match a drifted selector against elements in the pruned DOM and synthesize a locator."""
        target_tokens = _camel_and_kebab_tokens(broken_selector)
        best_tag: Tag | None = None
        best_score = 0.0

        candidates = soup.find_all(["button", "input", "a", "select", "textarea", "div", "span"])
        for tag in candidates:
            if not isinstance(tag, Tag):
                continue
            has_identity = any(
                k in tag.attrs
                for k in ("data-test", "data-testid", "id", "name", "placeholder", "role", "value")
            )
            if not has_identity and tag.name not in {"button", "input", "a"}:
                continue

            attr_blob = " ".join(
                str(tag.get(k, ""))
                for k in (
                    "data-test",
                    "data-testid",
                    "id",
                    "name",
                    "placeholder",
                    "value",
                    "aria-label",
                    "title",
                )
            )
            text_blob = tag.get_text(" ", strip=True)
            candidate_tokens = _camel_and_kebab_tokens(f"{attr_blob} {text_blob}")
            if not candidate_tokens:
                continue

            overlap = target_tokens & candidate_tokens
            if not overlap:
                continue

            score = len(overlap) / max(1, len(target_tokens))
            if "data-test" in tag.attrs or "data-testid" in tag.attrs:
                score += 0.25
            if tag.name in {"button", "input"}:
                score += 0.15

            if score > best_score:
                best_score = score
                best_tag = tag

        if best_tag is None:
            return None, None

        if "data-test" in best_tag.attrs:
            dt = best_tag["data-test"]
            return best_tag, f'[data-test="{dt}"]'
        if "data-testid" in best_tag.attrs:
            dt = best_tag["data-testid"]
            return best_tag, f'[data-testid="{dt}"]'
        if "id" in best_tag.attrs:
            el_id = best_tag["id"]
            return best_tag, f"#{el_id}"
        if "placeholder" in best_tag.attrs:
            ph = best_tag["placeholder"]
            return best_tag, f'input[placeholder="{ph}"]'
        if "name" in best_tag.attrs:
            nm = best_tag["name"]
            return best_tag, f'[name="{nm}"]'
        return best_tag, None

    def analyze_failure(self, manifest: FailureManifest) -> FailureAnalysis:
        """Classify failure cause into a strict FailureAnalysis Pydantic model."""
        # 1. Check if LLM provider is available and returns valid FailureAnalysis
        system_prompt = (
            "You are a Principal QA & AI Root Cause Analysis engine. "
            "Analyze the Playwright test failure and respond ONLY with a flat JSON object "
            "(do NOT return a JSON schema definition) containing these exact keys:\n"
            "{\n"
            '  "category": "UI_SELECTOR_DRIFT" | "FLAKY_TIMEOUT" | "BACKEND_API_ERROR" | "BUSINESS_LOGIC_BUG" | "ASSERTION_FAIL",\n'
            '  "confidence_score": 0.95,\n'
            '  "summary": "Concise one-sentence summary of the failure",\n'
            '  "root_cause": "Detailed technical diagnosis explaining why the test failed",\n'
            '  "is_app_bug": false,\n'
            '  "suggested_locator": "[data-test=\\"...\\"] or null"\n'
            "}\n"
            "Safety requirement: If network_logs, console_logs, or traceback show HTTP 500/5xx status codes "
            "or Internal Server Error, you MUST set category='BACKEND_API_ERROR', is_app_bug=true, and suggested_locator=null. "
            "If a locator timed out because a CSS/ID selector drifted from the live DOM, set category='UI_SELECTOR_DRIFT' and is_app_bug=false."
        )
        user_prompt = (
            f"Test: {manifest.nodeid}\n"
            f"URL: {manifest.current_url}\n"
            f"Network Logs: {json.dumps([n.model_dump() for n in manifest.network_logs])}\n"
            f"Console Logs: {json.dumps(manifest.console_logs)}\n"
            f"Traceback:\n{manifest.traceback}\n"
            f"Test Source:\n{manifest.test_source}\n"
            f"Pruned DOM:\n{manifest.pruned_dom}"
        )
        llm_json = self._call_litellm_json(system_prompt, user_prompt)
        if llm_json is not None:
            try:
                analysis = FailureAnalysis.model_validate(llm_json)
                has_5xx = any(evt.status >= 500 for evt in manifest.network_logs) or (
                    "HTTP 500" in manifest.traceback
                )
                if has_5xx:
                    analysis.category = FailureCategory.BACKEND_API_ERROR
                    analysis.is_app_bug = True
                    analysis.suggested_locator = None
                elif analysis.category in {
                    FailureCategory.UI_SELECTOR_DRIFT,
                    FailureCategory.FLAKY_TIMEOUT,
                }:
                    analysis.is_app_bug = False
                return analysis
            except Exception as exc:
                logger.debug("LLM FailureAnalysis validation failed: %s", exc)

        # 2. Deterministic DOM + Network + Traceback RCA Engine
        server_5xx = [evt for evt in manifest.network_logs if evt.status >= 500]
        has_500_in_console = any(
            "500" in log and "Internal Server Error" in log for log in manifest.console_logs
        )
        has_500_in_dom_or_trace = (
            ("500" in manifest.pruned_dom and "Internal Server Error" in manifest.pruned_dom)
            or ("HTTP 500" in manifest.traceback)
            or ("status of 500" in manifest.traceback)
            or has_500_in_console
        )

        if server_5xx or has_500_in_dom_or_trace:
            evt = server_5xx[0] if server_5xx else None
            url = evt.url if evt else manifest.current_url
            status = evt.status if evt else 500
            payload = evt.response_body if evt else '{"error": "Internal Server Error", "code": 500}'
            return FailureAnalysis(
                category=FailureCategory.BACKEND_API_ERROR,
                confidence_score=0.98,
                summary=f"HTTP {status} Internal Server Error on '{url}' aborted the user journey.",
                root_cause=(
                    f"Captured HTTP {status} server failure from '{url}' returning payload "
                    f"{payload!r}. This is a genuine backend application defect, not a UI locator drift."
                ),
                is_app_bug=True,
                suggested_locator=None,
            )

        soup = BeautifulSoup(manifest.pruned_dom, "html.parser")
        suggested_locators: list[str] = []

        for match in LOCATOR_LINE_RE.finditer(manifest.test_source):
            selector = match.group("selector")
            if not self._selector_exists_in_dom(soup, selector):
                _, suggested = self._find_best_dom_element(soup, selector)
                if suggested and suggested not in suggested_locators:
                    suggested_locators.append(suggested)

        if suggested_locators:
            primary_suggestion = ", ".join(suggested_locators)
            return FailureAnalysis(
                category=FailureCategory.UI_SELECTOR_DRIFT,
                confidence_score=0.95,
                summary=(
                    f"Test failed due to obsolete UI selector(s); resilient replacement "
                    f"found in pruned DOM: {primary_suggestion}."
                ),
                root_cause=(
                    "Target element exists in the live DOM with intact semantic 'data-test' / 'id' "
                    "attributes, but the test references a drifted or legacy CSS/ID selector that "
                    "timed out waiting for resolution."
                ),
                is_app_bug=False,
                suggested_locator=primary_suggestion,
            )

        if "Timeout" in manifest.traceback or "TimeoutError" in manifest.traceback:
            return FailureAnalysis(
                category=FailureCategory.FLAKY_TIMEOUT,
                confidence_score=0.82,
                summary="Playwright locator action timed out waiting for target element state.",
                root_cause=(
                    "Element did not become actionable within the configured timeout window. "
                    "No HTTP 5xx backend errors were observed."
                ),
                is_app_bug=False,
                suggested_locator=None,
            )

        return FailureAnalysis(
            category=FailureCategory.ASSERTION_FAIL,
            confidence_score=0.80,
            summary="Playwright assertion failed against actual page state.",
            root_cause="Test expectation did not match rendered DOM state.",
            is_app_bug=True,
            suggested_locator=None,
        )

    def generate_patch_plan(
        self,
        manifest: FailureManifest,
        analysis: FailureAnalysis,
    ) -> PatchPlan:
        """Synthesize a safe, AST-validated PatchPlan for UI selector drift."""
        if analysis.is_app_bug:
            return PatchPlan(
                can_heal=False,
                target_file=manifest.test_file,
                old_snippet="",
                new_snippet="",
                explanation="Healing bypassed because failure is classified as a real application bug.",
            )

        soup = BeautifulSoup(manifest.pruned_dom, "html.parser")
        source_lines = manifest.test_source.splitlines()
        changed_indices: list[int] = []
        updated_lines = list(source_lines)
        replacements_desc: list[str] = []

        for idx, line in enumerate(source_lines):
            match = LOCATOR_LINE_RE.search(line)
            if not match:
                continue
            broken_selector = match.group("selector")
            if self._selector_exists_in_dom(soup, broken_selector):
                continue

            _, new_selector = self._find_best_dom_element(soup, broken_selector)
            if new_selector:
                new_line = (
                    line[: match.start()]
                    + f"page.locator('{new_selector}')"
                    + line[match.end() :]
                )
                if new_line != line:
                    updated_lines[idx] = new_line
                    changed_indices.append(idx)
                    replacements_desc.append(f"'{broken_selector}' -> '{new_selector}'")

        if changed_indices:
            start_idx = min(changed_indices)
            end_idx = max(changed_indices)
            old_snippet = "\n".join(source_lines[start_idx : end_idx + 1])
            new_snippet = "\n".join(updated_lines[start_idx : end_idx + 1])
            heuristic_plan = PatchPlan(
                can_heal=True,
                target_file=manifest.test_file,
                old_snippet=old_snippet,
                new_snippet=new_snippet,
                explanation=(
                    "Replaced drifted CSS/ID selector(s) with resilient semantic "
                    f"data-test locator(s): {', '.join(replacements_desc)}"
                ),
            )
        else:
            heuristic_plan = None

        system_prompt = (
            "You are a Principal Playwright Automation Architect. Respond ONLY with a flat JSON "
            "object (do NOT return a JSON schema definition) containing these exact keys:\n"
            "{\n"
            '  "can_heal": true,\n'
            '  "target_file": "path/to/test_file.py",\n'
            '  "old_snippet": "exact lines from the test source to replace",\n'
            '  "new_snippet": "updated lines using resilient locators",\n'
            '  "explanation": "why this locator replacement resolves the drift"\n'
            "}\n"
            "NEVER remove assert or expect() statements."
        )
        candidate_hint = (
            f"\nCandidate DOM replacements detected: {', '.join(replacements_desc)}\n"
            f"Candidate old_snippet:\n{heuristic_plan.old_snippet}\n"
            f"Candidate new_snippet:\n{heuristic_plan.new_snippet}\n"
            if heuristic_plan is not None
            else ""
        )
        user_prompt = (
            f"File: {manifest.test_file}\n"
            f"Source:\n{manifest.test_source}\n"
            f"Pruned DOM:\n{manifest.pruned_dom}\n"
            f"Analysis: {analysis.model_dump_json()}"
            f"{candidate_hint}"
        )
        llm_json = self._call_litellm_json(system_prompt, user_prompt)
        if llm_json is not None:
            try:
                llm_plan = PatchPlan.model_validate(llm_json)
                if llm_plan.can_heal and llm_plan.old_snippet.strip() in manifest.test_source:
                    patched_preview = manifest.test_source.replace(
                        llm_plan.old_snippet, llm_plan.new_snippet, 1
                    )
                    CodePatcher.validate_code_safety(manifest.test_source, patched_preview)
                    return llm_plan
            except Exception as exc:
                logger.debug("LLM PatchPlan validation fell back to AST/DOM plan: %s", exc)

        if heuristic_plan is not None:
            return heuristic_plan

        return PatchPlan(
            can_heal=False,
            target_file=manifest.test_file,
            old_snippet="",
            new_snippet="",
            explanation="Unable to identify a deterministic replacement locator in the pruned DOM.",
        )

    @staticmethod
    def _extract_repro_steps_from_source(manifest: FailureManifest, endpoint: str, status_code: int) -> list[str]:
        """Dynamically extract human-readable reproduction steps from test source code."""
        steps: list[str] = []
        for raw_line in manifest.test_source.splitlines():
            line = raw_line.strip()
            if not line or line.startswith(("#", "def ", "import ", "from ", '"""')):
                continue
            goto_match = re.search(r'page\.goto\([\'"]([^\'"]+)[\'"]\)', line)
            if goto_match:
                steps.append(f"Navigate to '{goto_match.group(1)}'.")
                continue
            fill_match = re.search(
                r'page\.locator\([\'"]([^\'"]+)[\'"]\)\.fill\([\'"]([^\'"]+)[\'"]\)', line
            )
            if fill_match:
                locator_str, val_str = fill_match.groups()
                masked_val = "***" if "pass" in locator_str.lower() else val_str
                steps.append(f"Populate '{locator_str}' with '{masked_val}'.")
                continue
            click_match = re.search(r'page\.locator\([\'"]([^\'"]+)[\'"]\)\.click\(\)', line)
            if click_match:
                steps.append(f"Click interactive element '{click_match.group(1)}'.")

        steps.append(f"Observe HTTP {status_code} failure response from '{endpoint}'.")
        return steps

    def generate_bug_report(
        self,
        manifest: FailureManifest,
        analysis: FailureAnalysis,
    ) -> BugReport:
        """Construct a structured BugReport model for a real application defect."""
        server_5xx = [evt for evt in manifest.network_logs if evt.status >= 500]
        primary_evt = server_5xx[0] if server_5xx else None
        endpoint = primary_evt.url if primary_evt else (manifest.current_url or "unknown-endpoint")
        status_code = primary_evt.status if primary_evt else 500
        resp_body = (
            primary_evt.response_body
            if primary_evt and primary_evt.response_body
            else f'{{"error": "Internal Server Error", "code": {status_code}}}'
        )

        system_prompt = (
            "You are a Principal QA Engineer. Respond ONLY with a flat JSON object "
            "(do NOT return a JSON schema definition) containing these exact keys:\n"
            "{\n"
            '  "title": "Clear actionable defect title",\n'
            '  "severity": "CRITICAL" | "HIGH" | "MEDIUM" | "LOW",\n'
            '  "affected_endpoint_or_screen": "Full endpoint URL or screen",\n'
            '  "steps_to_reproduce": ["Step 1", "Step 2", "Step 3"],\n'
            '  "expected_result": "Expected HTTP 200 OK and UI behavior",\n'
            '  "actual_result": "Actual HTTP 500 Internal Server Error and payload",\n'
            '  "technical_diagnostics": "Technical diagnostics and stack trace summary"\n'
            "}"
        )
        user_prompt = (
            f"Test: {manifest.nodeid}\n"
            f"Endpoint: {endpoint}\n"
            f"Analysis: {analysis.model_dump_json()}\n"
            f"Network Logs: {json.dumps([n.model_dump() for n in manifest.network_logs])}\n"
            f"Traceback:\n{manifest.traceback}"
        )
        llm_json = self._call_litellm_json(system_prompt, user_prompt)
        if llm_json is not None:
            try:
                return BugReport.model_validate(llm_json)
            except Exception as exc:
                logger.debug("LLM BugReport validation fell back to deterministic report: %s", exc)

        repro_steps = self._extract_repro_steps_from_source(manifest, endpoint, status_code)
        return BugReport(
            title=f"HTTP {status_code} Internal Server Error on Endpoint ({endpoint})",
            severity="CRITICAL",
            affected_endpoint_or_screen=endpoint,
            steps_to_reproduce=repro_steps,
            expected_result=(
                f"Endpoint '{endpoint}' responds with HTTP 200 OK and satisfies test assertions "
                f"in '{manifest.nodeid}'."
            ),
            actual_result=(
                f"Backend endpoint '{endpoint}' returned HTTP {status_code} Internal Server Error "
                f"with payload: {resp_body}"
            ),
            technical_diagnostics=(
                f"Playwright network interceptor captured HTTP {status_code} on "
                f"{primary_evt.method if primary_evt else 'GET'} {endpoint}. "
                f"Self-healing safety gate (is_app_bug=True) halted test mutation to prevent "
                "masking a critical backend failure."
            ),
        )


class SelfHealingRunner:
    """Orchestrates initial pytest execution, artifact collection, RCA triage, and healing loops."""

    def __init__(
        self,
        target_dir: Path | str = "demo_tests",
        model_name: str | None = None,
        max_attempts: int = 3,
        artifact_root: Path | str = DEFAULT_ARTIFACT_ROOT,
        reporter: HealingReporter | None = None,
    ) -> None:
        self.target_dir = Path(target_dir)
        self.rca_engine = LLMRootCauseEngine(model_name=model_name)
        self.model_name = self.rca_engine.model_name
        self.max_attempts = max_attempts
        self.artifact_root = Path(artifact_root)
        self.collector = FailureCollector(artifact_root=self.artifact_root)
        self.patcher = CodePatcher(backup_dir=self.artifact_root / "backups")
        self.bug_reporter = BugReportGenerator(output_dir=self.artifact_root / "bug_reports")
        self.reporter = reporter or HealingReporter()

    def _run_pytest_command(self, target: str) -> subprocess.CompletedProcess[str]:
        """Run pytest in a subprocess and capture stdout/stderr."""
        env = os.environ.copy()
        env["PLAYWRIGHT_HEAL_ARTIFACT_DIR"] = self.artifact_root.as_posix()
        env["PYTHONUTF8"] = "1"
        cmd = [
            sys.executable,
            "-m",
            "pytest",
            target,
            "-v",
            "--tb=short",
            "-o",
            f"testpaths={self.target_dir.as_posix()}",
        ]
        return subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            env=env,
            check=False,
        )

    @staticmethod
    def _parse_pytest_outcomes(stdout: str) -> dict[str, Literal["PASSED", "FAILED"]]:
        """Parse pytest -v output lines to extract per-test PASSED/FAILED status."""
        results: dict[str, Literal["PASSED", "FAILED"]] = {}
        pattern = re.compile(
            r"^(?P<nodeid>\S+\.py::\S+)\s+(?P<status>PASSED|FAILED|ERROR)",
            re.MULTILINE,
        )
        for match in pattern.finditer(stdout):
            nodeid = match.group("nodeid").strip()
            raw_status = match.group("status").strip()
            base_nodeid = re.sub(r"\[.*\]$", "", nodeid)
            results[base_nodeid] = "PASSED" if raw_status == "PASSED" else "FAILED"
        return results

    def run_suite(self) -> SuiteSummary:
        """Execute the full closed-loop self-healing workflow across target_dir."""
        started_at = datetime.now(UTC).isoformat()
        self.reporter.print_banner(self.target_dir.as_posix(), self.model_name)

        # Clean stale manifests before initial suite run (preserve backups if any)
        if self.artifact_root.exists():
            for manifest_file in self.artifact_root.glob("*/manifest.json"):
                try:
                    manifest_file.unlink()
                except OSError:
                    pass

        with Progress(
            SpinnerColumn(),
            TextColumn("[progress.description]{task.description}"),
            BarColumn(),
            TimeElapsedColumn(),
            console=self.reporter.console,
        ) as progress:
            suite_task = progress.add_task(
                f"[cyan]Executing Playwright suite in {self.target_dir.as_posix()}...",
                total=1,
            )
            initial_proc = self._run_pytest_command(self.target_dir.as_posix())
            progress.update(suite_task, completed=1)

        parsed_outcomes = self._parse_pytest_outcomes(initial_proc.stdout)
        outcomes: list[TestHealingOutcome] = []

        # Record all initially passing tests
        for nodeid, status in parsed_outcomes.items():
            test_file, _, test_func = nodeid.partition("::")
            if status == "PASSED":
                outcomes.append(
                    TestHealingOutcome(
                        test_name=test_func,
                        nodeid=nodeid,
                        test_file=test_file,
                        initial_status="PASSED",
                        final_status="PASSED",
                        attempts_used=0,
                    )
                )

        # Process each failed test using its captured FailureManifest
        failed_nodeids = [n for n, s in parsed_outcomes.items() if s == "FAILED"]
        for nodeid in failed_nodeids:
            test_file, _, test_func = nodeid.partition("::")
            manifest = self.collector.load_manifest(test_func)
            if manifest is None:
                outcomes.append(
                    TestHealingOutcome(
                        test_name=test_func,
                        nodeid=nodeid,
                        test_file=test_file,
                        initial_status="FAILED",
                        final_status="UNRESOLVED",
                        attempts_used=0,
                    )
                )
                continue

            analysis = self.rca_engine.analyze_failure(manifest)
            self.reporter.print_original_failure(manifest, analysis)

            # ================================================================
            # SAFETY GATE: Halt immediately if failure is a real App/Backend Bug
            # ================================================================
            if analysis.is_app_bug:
                bug_report = self.rca_engine.generate_bug_report(manifest, analysis)
                report_path, gh_url = self.bug_reporter.write_report(
                    bug_report,
                    analysis,
                    manifest,
                )
                self.reporter.print_app_bug_alert(
                    manifest,
                    analysis,
                    report_path,
                    github_issue_url=gh_url,
                )
                outcomes.append(
                    TestHealingOutcome(
                        test_name=test_func,
                        nodeid=nodeid,
                        test_file=manifest.test_file,
                        initial_status="FAILED",
                        final_status="APP_BUG",
                        attempts_used=0,
                        analysis=analysis,
                        bug_report_path=report_path.as_posix(),
                        github_issue_url=gh_url,
                        token_stats=manifest.token_stats,
                    )
                )
                continue

            # ================================================================
            # SELF-HEALING LOOP: Bounded retry loop (max_attempts = 3)
            # ================================================================
            healed = False
            last_diff = ""
            last_plan: PatchPlan | None = None
            attempts_used = 0
            current_manifest = manifest
            current_analysis = analysis

            for attempt in range(1, self.max_attempts + 1):
                attempts_used = attempt
                plan = self.rca_engine.generate_patch_plan(current_manifest, current_analysis)
                last_plan = plan
                if not plan.can_heal:
                    break

                self.reporter.print_healing_attempt(attempt, self.max_attempts, plan)
                try:
                    patch_res = self.patcher.apply_patch(plan)
                    last_diff = patch_res.unified_diff
                except PatchValidationError as exc:
                    logger.warning("Patch rejected by safety guard: %s", exc)
                    break

                rerun_proc = self._run_pytest_command(nodeid)
                if rerun_proc.returncode == 0:
                    healed = True
                    self.reporter.print_healed_success(
                        nodeid=nodeid,
                        attempt=attempt,
                        max_attempts=self.max_attempts,
                        unified_diff=last_diff,
                    )
                    break

                # Refresh manifest from latest attempt if still failing
                refreshed = self.collector.load_manifest(test_func)
                if refreshed is not None:
                    current_manifest = refreshed
                    current_analysis = self.rca_engine.analyze_failure(current_manifest)
                    if current_analysis.is_app_bug:
                        self.patcher.rollback(manifest.test_file)
                        break

            if healed:
                outcomes.append(
                    TestHealingOutcome(
                        test_name=test_func,
                        nodeid=nodeid,
                        test_file=manifest.test_file,
                        initial_status="FAILED",
                        final_status="HEALED",
                        attempts_used=attempts_used,
                        analysis=analysis,
                        patch_plan=last_plan,
                        unified_diff=last_diff,
                        token_stats=manifest.token_stats,
                    )
                )
            else:
                self.patcher.rollback(manifest.test_file)
                self.reporter.print_unresolved_failure(nodeid, self.max_attempts)
                outcomes.append(
                    TestHealingOutcome(
                        test_name=test_func,
                        nodeid=nodeid,
                        test_file=manifest.test_file,
                        initial_status="FAILED",
                        final_status="UNRESOLVED",
                        attempts_used=attempts_used,
                        analysis=analysis,
                        patch_plan=last_plan,
                        token_stats=manifest.token_stats,
                    )
                )

        # Compute aggregated suite telemetry
        token_outcomes = [o.token_stats for o in outcomes if o.token_stats is not None]
        total_raw = sum(t.raw_chars for t in token_outcomes)
        total_pruned = sum(t.pruned_chars for t in token_outcomes)
        total_tokens_saved = sum(t.tokens_saved_est for t in token_outcomes)
        avg_savings = (
            round(sum(t.token_savings_pct for t in token_outcomes) / len(token_outcomes), 2)
            if token_outcomes
            else 0.0
        )

        summary = SuiteSummary(
            target_dir=self.target_dir.as_posix(),
            model_name=self.model_name,
            total_tests=len(outcomes),
            passed_initially=sum(1 for o in outcomes if o.initial_status == "PASSED"),
            auto_healed=sum(1 for o in outcomes if o.final_status == "HEALED"),
            true_app_bugs=sum(1 for o in outcomes if o.final_status == "APP_BUG"),
            unresolved=sum(1 for o in outcomes if o.final_status == "UNRESOLVED"),
            total_raw_chars=total_raw,
            total_pruned_chars=total_pruned,
            avg_token_savings_pct=avg_savings,
            total_tokens_saved=total_tokens_saved,
            outcomes=outcomes,
            started_at=started_at,
            completed_at=datetime.now(UTC).isoformat(),
        )

        self.artifact_root.mkdir(parents=True, exist_ok=True)
        summary_file = self.artifact_root / "last_run_summary.json"
        summary_file.write_text(summary.model_dump_json(indent=2), encoding="utf-8")

        self.reporter.print_summary_table(summary)
        self.reporter.write_github_step_summary(summary)
        return summary
