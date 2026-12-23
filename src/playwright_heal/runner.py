"""Closed-loop self-healing orchestrator and isolated pytest re-runner."""

from __future__ import annotations

import importlib.metadata
import logging
import os
import re
import subprocess
import sys
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal

from rich.progress import BarColumn, Progress, SpinnerColumn, TextColumn, TimeElapsedColumn

from playwright_heal.analyzer import (
    DEFAULT_MODEL,
    LLMRootCauseEngine,
    resolve_configured_model,
)
from playwright_heal.bug_reporter import BugReportGenerator
from playwright_heal.collector import DEFAULT_ARTIFACT_ROOT, FailureCollector
from playwright_heal.models import (
    FailureAnalysis,
    FailureManifest,
    PatchPlan,
    SuiteSummary,
    TestHealingOutcome,
)
from playwright_heal.patcher import CodePatcher, PatchValidationError
from playwright_heal.reporter import HealingReporter

logger = logging.getLogger(__name__)

__all__ = [
    "DEFAULT_MODEL",
    "LLMRootCauseEngine",
    "SelfHealingRunner",
    "resolve_configured_model",
]


class SelfHealingRunner:
    """Orchestrates initial pytest execution, artifact collection, RCA triage, and healing loops."""

    def __init__(
        self,
        target_dir: Path | str = "demo_tests",
        model_name: str | None = None,
        max_attempts: int = 3,
        artifact_root: Path | str = DEFAULT_ARTIFACT_ROOT,
        reporter: HealingReporter | None = None,
        create_github_issue: bool = False,
    ) -> None:
        self.target_dir = Path(target_dir)
        self.rca_engine = LLMRootCauseEngine(model_name=model_name)
        self.model_name = self.rca_engine.model_name
        self.max_attempts = max_attempts
        self.artifact_root = Path(artifact_root)
        self.create_github_issue = create_github_issue
        self.collector = FailureCollector(artifact_root=self.artifact_root)
        self.patcher = CodePatcher(backup_dir=self.artifact_root / "backups")
        self.bug_reporter = BugReportGenerator(output_dir=self.artifact_root / "bug_reports")
        self.reporter = reporter or HealingReporter()

    @staticmethod
    def _has_pytest11_entrypoint() -> bool:
        """Check whether playwright_heal is already registered via pytest11 entrypoints."""
        eps = importlib.metadata.entry_points(group="pytest11")
        return any(ep.name == "playwright_heal" for ep in eps)

    def _run_pytest_command(self, target: str) -> subprocess.CompletedProcess[str]:
        """Run pytest in a subprocess with the failure-capture plugin loaded."""
        env = os.environ.copy()
        env["PLAYWRIGHT_HEAL_ARTIFACT_DIR"] = self.artifact_root.as_posix()
        env["PYTHONUTF8"] = "1"
        testpaths_dir = self.target_dir if self.target_dir.is_dir() else self.target_dir.parent
        cmd = [
            sys.executable,
            "-m",
            "pytest",
            target,
        ]
        if not self._has_pytest11_entrypoint():
            cmd.extend(["-p", "playwright_heal.pytest_plugin"])
        cmd.extend(
            [
                "-v",
                "--tb=short",
                "--color=no",
                "-o",
                f"testpaths={testpaths_dir.as_posix()}",
            ]
        )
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
        """Parse pytest -v output lines while preserving full parametrized nodeids."""
        results: dict[str, Literal["PASSED", "FAILED"]] = {}
        pattern = re.compile(
            r"^(?!FAILED |ERROR )(?P<nodeid>.+?\.py::.+?)[ \t]+(?P<status>PASSED|FAILED|ERROR)(?:[ \t]|$)",
            re.MULTILINE,
        )
        for match in pattern.finditer(stdout):
            nodeid = match.group("nodeid").strip()
            raw_status = match.group("status").strip()
            results[nodeid] = "PASSED" if raw_status == "PASSED" else "FAILED"
        return results

    @staticmethod
    def _aggregate_inference_mode(
        outcomes: list[TestHealingOutcome],
    ) -> Literal["litellm", "heuristic", "mixed", "none"]:
        """Determine overall inference mode across all analyzed failures."""
        sources = {o.inference_source for o in outcomes if o.inference_source != "none"}
        if not sources:
            return "none"
        if sources == {"litellm"}:
            return "litellm"
        if sources == {"heuristic"}:
            return "heuristic"
        return "mixed"

    def _report_defect(
        self,
        manifest: FailureManifest,
        analysis: FailureAnalysis,
        analysis_source: Literal["litellm", "heuristic"],
        attempts: int,
    ) -> TestHealingOutcome:
        bug_report = self.rca_engine.generate_bug_report(manifest, analysis)
        report_source = self.rca_engine.last_inference_source
        outcome_source: Literal["litellm", "heuristic"] = (
            "litellm" if analysis_source == "litellm" or report_source == "litellm" else "heuristic"
        )
        report_path, gh_url = self.bug_reporter.write_report(
            bug_report,
            analysis,
            manifest,
            create_github_issue=self.create_github_issue,
        )
        self.reporter.print_app_bug_alert(
            manifest,
            analysis,
            report_path,
            github_issue_url=gh_url,
        )
        return TestHealingOutcome(
            test_name=manifest.nodeid.partition("::")[2],
            nodeid=manifest.nodeid,
            test_file=manifest.test_file,
            initial_status="FAILED",
            final_status="APP_BUG",
            attempts_used=attempts,
            analysis=analysis,
            bug_report_path=report_path.as_posix(),
            github_issue_url=gh_url,
            token_stats=manifest.token_stats,
            inference_source=outcome_source,
        )

    def run_suite(self) -> SuiteSummary:
        """Execute the full closed-loop self-healing workflow across target_dir."""
        started_at = datetime.now(UTC).isoformat()
        self.reporter.print_banner(self.target_dir.as_posix(), self.model_name)

        if self.artifact_root.exists():
            for manifest_file in self.artifact_root.glob("*/manifest.json"):
                try:
                    manifest_file.unlink()
                except OSError as exc:
                    logger.debug("Could not remove stale manifest %s: %s", manifest_file, exc)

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

        if (
            initial_proc.returncode not in (0, 1)
            or not parsed_outcomes
            or (initial_proc.returncode == 1 and "FAILED" not in parsed_outcomes.values())
        ):
            err_text = (initial_proc.stderr or initial_proc.stdout).strip()[:1500]
            if not err_text:
                err_text = (
                    f"pytest exited with code {initial_proc.returncode} and collected 0 tests."
                )
            self.reporter.print_collection_error(err_text)
            summary = SuiteSummary(
                target_dir=self.target_dir.as_posix(),
                model_name=self.model_name,
                max_attempts=self.max_attempts,
                inference_mode="none",
                collection_error=err_text,
                started_at=started_at,
                completed_at=datetime.now(UTC).isoformat(),
            )
            self._persist_and_publish_summary(summary, print_table=False)
            return summary

        outcomes: list[TestHealingOutcome] = []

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
                        inference_source="none",
                    )
                )

        failed_nodeids = [n for n, s in parsed_outcomes.items() if s == "FAILED"]
        for nodeid in failed_nodeids:
            test_file, _, test_func = nodeid.partition("::")
            manifest = self.collector.load_manifest(nodeid)
            if manifest is None:
                outcomes.append(
                    TestHealingOutcome(
                        test_name=test_func,
                        nodeid=nodeid,
                        test_file=test_file,
                        initial_status="FAILED",
                        final_status="UNRESOLVED",
                        attempts_used=0,
                        inference_source="none",
                    )
                )
                continue

            analysis = self.rca_engine.analyze_failure(manifest)
            analysis_source = self.rca_engine.last_inference_source
            self.reporter.print_original_failure(manifest, analysis)

            if analysis.is_app_bug:
                outcomes.append(self._report_defect(manifest, analysis, analysis_source, 0))
                continue

            healed = False
            last_diff = ""
            last_plan: PatchPlan | None = None
            attempts_used = 0
            current_manifest = manifest
            current_analysis = analysis
            used_litellm = analysis_source == "litellm"

            target = Path(manifest.test_file).resolve()
            scope = self.target_dir.resolve()
            applied = False
            try:
                for attempt in range(1, self.max_attempts + 1):
                    attempts_used = attempt
                    plan = self.rca_engine.generate_patch_plan(current_manifest, current_analysis)
                    if self.rca_engine.last_inference_source == "litellm":
                        used_litellm = True
                    last_plan = plan
                    if not plan.can_heal:
                        break

                    if (
                        Path(plan.target_file).resolve() != target
                        or not (target == scope or target.is_relative_to(scope))
                        or target.suffix != ".py"
                    ):
                        logger.warning("Rejected patch outside the failing test file.")
                        break
                    self.reporter.print_healing_attempt(attempt, self.max_attempts, plan)
                    try:
                        patch_res = self.patcher.apply_patch(plan)
                        applied = True
                        last_diff = patch_res.unified_diff
                    except PatchValidationError as exc:
                        logger.warning("Patch rejected by safety guard: %s", exc)
                        break

                    rerun_proc = self._run_pytest_command(nodeid)
                    if (
                        rerun_proc.returncode == 0
                        and self._parse_pytest_outcomes(rerun_proc.stdout).get(nodeid) == "PASSED"
                    ):
                        healed = True
                        self.patcher.accept(target)
                        self.reporter.print_healed_success(
                            nodeid=nodeid,
                            attempt=attempt,
                            max_attempts=self.max_attempts,
                            unified_diff=last_diff,
                        )
                        break

                    refreshed = self.collector.load_manifest(nodeid)
                    if refreshed is not None:
                        current_manifest = refreshed
                        current_analysis = self.rca_engine.analyze_failure(current_manifest)
                        if self.rca_engine.last_inference_source == "litellm":
                            used_litellm = True
                        if current_analysis.is_app_bug:
                            break
            finally:
                if applied and not healed:
                    self.patcher.rollback(target)

            final_source: Literal["litellm", "heuristic"] = (
                "litellm" if used_litellm else "heuristic"
            )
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
                        inference_source=final_source,
                    )
                )
            else:
                if current_analysis.is_app_bug:
                    outcomes.append(
                        self._report_defect(
                            current_manifest, current_analysis, final_source, attempts_used
                        )
                    )
                    continue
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
                        inference_source=final_source,
                    )
                )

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
            max_attempts=self.max_attempts,
            inference_mode=self._aggregate_inference_mode(outcomes),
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

        self._persist_and_publish_summary(summary, print_table=True)
        return summary

    def _persist_and_publish_summary(self, summary: SuiteSummary, *, print_table: bool) -> None:
        """Persist last_run_summary.json, print terminal tables, and publish CI step summary."""
        self.artifact_root.mkdir(parents=True, exist_ok=True)
        summary_file = self.artifact_root / "last_run_summary.json"
        summary_file.write_text(summary.model_dump_json(indent=2), encoding="utf-8")

        if print_table:
            self.reporter.print_summary_table(summary)
        self.reporter.write_github_step_summary(summary)
