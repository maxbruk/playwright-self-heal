"""Rich terminal UI reporter and $GITHUB_STEP_SUMMARY Markdown publisher."""

from __future__ import annotations

import contextlib
import os
import sys
from pathlib import Path

from rich.box import ROUNDED
from rich.console import Console
from rich.markup import escape
from rich.panel import Panel
from rich.syntax import Syntax
from rich.table import Table
from rich.text import Text

from playwright_heal.models import (
    FailureAnalysis,
    FailureManifest,
    PatchPlan,
    SuiteSummary,
)


def get_utf8_console() -> Console:
    """Create a Rich Console with UTF-8 stdout encoding enforced on Windows."""
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if callable(reconfigure):
            with contextlib.suppress(Exception):
                reconfigure(encoding="utf-8", errors="replace")
    return Console(highlight=True, soft_wrap=False)


class HealingReporter:
    """Renders Rich status panels, syntax-highlighted diffs, summary tables, and CI step summaries."""

    def __init__(self, console: Console | None = None) -> None:
        self.console = console or get_utf8_console()

    def print_banner(self, target_dir: str, model_name: str) -> None:
        """Display the CLI startup header panel."""
        header = Text()
        header.append("playwright-self-heal", style="bold cyan")
        header.append(" | Closed-Loop AI Root Cause Analysis & Self-Healing Engine\n", style="white")
        header.append("Target Suite: ", style="dim")
        header.append(f"{target_dir}    ", style="bold yellow")
        header.append("LLM Model: ", style="dim")
        header.append(f"{model_name}", style="bold magenta")
        self.console.print(
            Panel(
                header,
                title="[bold cyan]Playwright Self-Heal[/bold cyan]",
                border_style="cyan",
                box=ROUNDED,
            )
        )

    def print_collection_error(self, error_text: str) -> None:
        """Render an explicit error panel when pytest fails during collection or startup."""
        self.console.print(
            Panel(
                f"[bold red]Pytest failed before completing test collection or execution.[/bold red]\n"
                f"[dim]{escape(error_text)}[/dim]",
                title="[bold white on red] ❌ PYTEST EXECUTION ERROR [/bold white on red]",
                border_style="bright_red",
                box=ROUNDED,
            )
        )

    def print_original_failure(
        self,
        manifest: FailureManifest,
        analysis: FailureAnalysis,
    ) -> None:
        """Render the 🔴 FAIL (Original) status panel with token reduction & RCA metrics."""
        body = (
            f"[bold white]Test:[/bold white] [cyan]{escape(manifest.nodeid)}[/cyan]\n"
            f"[bold white]Category:[/bold white] [bold yellow]{escape(analysis.category.value)}[/bold yellow] "
            f"(Confidence: [bold]{analysis.confidence_score:.0%}[/bold])\n"
            f"[bold white]DOM Pruning:[/bold white] [green]{escape(manifest.token_stats.format_log())}[/green]\n"
            f"[bold white]Summary:[/bold white] {escape(analysis.summary)}\n"
            f"[bold white]Root Cause:[/bold white] [dim]{escape(analysis.root_cause)}[/dim]"
        )
        self.console.print(
            Panel(
                body,
                title="[bold red]🔴 FAIL (Original)[/bold red]",
                border_style="red",
                box=ROUNDED,
            )
        )

    def print_healing_attempt(
        self,
        attempt: int,
        max_attempts: int,
        plan: PatchPlan,
    ) -> None:
        """Render the 🟡 HEALING ATTEMPT [k/N] status panel."""
        body = (
            f"[bold white]Target File:[/bold white] [cyan]{escape(plan.target_file)}[/cyan]\n"
            f"[bold white]Strategy:[/bold white] {escape(plan.explanation)}\n"
            f"[bold white]Replacing:[/bold white] [red]{escape(plan.old_snippet.strip())}[/red]\n"
            f"[bold white]With:[/bold white]      [green]{escape(plan.new_snippet.strip())}[/green]"
        )
        self.console.print(
            Panel(
                body,
                title=(
                    f"[bold yellow]🟡 HEALING ATTEMPT [{attempt}/{max_attempts}] "
                    f"(Patching locator...)[/bold yellow]"
                ),
                border_style="yellow",
                box=ROUNDED,
            )
        )

    def print_healed_success(
        self,
        nodeid: str,
        attempt: int,
        max_attempts: int,
        unified_diff: str,
    ) -> None:
        """Render the 🟢 HEALED panel and syntax-highlighted unified diff."""
        self.console.print(
            Panel(
                f"[bold green]Isolated re-run passed on attempt {attempt}/{max_attempts}![/bold green]\n"
                f"[bold white]Verified Test:[/bold white] [cyan]{escape(nodeid)}[/cyan]",
                title="[bold green]🟢 HEALED (Test passing verified)[/bold green]",
                border_style="green",
                box=ROUNDED,
            )
        )
        if unified_diff.strip():
            syntax = Syntax(
                unified_diff,
                "diff",
                theme="monokai",
                line_numbers=True,
                word_wrap=True,
            )
            self.console.print(
                Panel(
                    syntax,
                    title="[bold green]Unified Code Patch Diff[/bold green]",
                    border_style="green",
                    box=ROUNDED,
                )
            )

    def print_app_bug_alert(
        self,
        manifest: FailureManifest,
        analysis: FailureAnalysis,
        report_path: Path,
        github_issue_url: str | None = None,
    ) -> None:
        """Render the 🚨 APP BUG DETECTED red alert panel when safety gate halts healing."""
        gh_line = (
            f"\n[bold white]GitHub Issue:[/bold white] [underline cyan]{escape(github_issue_url)}[/underline cyan]"
            if github_issue_url
            else ""
        )
        body = (
            "[bold red]Application Bug Detected. Healing Bypassed.[/bold red]\n"
            f"[bold white]Test Preserved:[/bold white] [cyan]{escape(manifest.nodeid)}[/cyan]\n"
            f"[bold white]Defect Category:[/bold white] [bold red]{escape(analysis.category.value)}[/bold red]\n"
            f"[bold white]Diagnosis:[/bold white] {escape(analysis.root_cause)}\n"
            f"[bold white]Bug Report Saved:[/bold white] [bold yellow]{escape(report_path.as_posix())}[/bold yellow]"
            f"{gh_line}"
        )
        self.console.print(
            Panel(
                body,
                title="[bold white on red] 🚨 APP BUG DETECTED (Report logged, test preserved) [/bold white on red]",
                border_style="bright_red",
                box=ROUNDED,
            )
        )

    def print_unresolved_failure(self, nodeid: str, max_attempts: int) -> None:
        """Render panel when a test remains unresolved after exhausting healing attempts."""
        self.console.print(
            Panel(
                f"[bold red]Test failed after {max_attempts} healing attempts. "
                f"Original test code has been restored.[/bold red]\n"
                f"[bold white]Test:[/bold white] [cyan]{escape(nodeid)}[/cyan]",
                title="[bold red]❌ UNRESOLVED (Max attempts exhausted)[/bold red]",
                border_style="red",
                box=ROUNDED,
            )
        )

    def print_summary_table(self, summary: SuiteSummary) -> None:
        """Render the per-test breakdown table and final executive KPI summary table."""
        details_table = Table(
            title="Per-Test Self-Healing & RCA Breakdown",
            box=ROUNDED,
            show_lines=True,
            header_style="bold cyan",
        )
        details_table.add_column("Test Function", style="white", no_wrap=True)
        details_table.add_column("Initial", justify="center")
        details_table.add_column("Final Status", justify="center")
        details_table.add_column("RCA Category", justify="center")
        details_table.add_column("DOM Token Reduction", justify="right")
        details_table.add_column("Action / Artifact", style="dim")

        for item in summary.outcomes:
            init_badge = (
                "[green]PASSED[/green]"
                if item.initial_status == "PASSED"
                else "[red]FAILED[/red]"
            )
            if item.final_status == "PASSED":
                final_badge = "[bold green]🟢 PASSED[/bold green]"
            elif item.final_status == "HEALED":
                final_badge = (
                    f"[bold green]🟢 HEALED ({item.attempts_used}/{summary.max_attempts})[/bold green]"
                )
            elif item.final_status == "APP_BUG":
                final_badge = "[bold red]🚨 APP BUG (BYPASSED)[/bold red]"
            else:
                final_badge = "[bold red]🔴 UNRESOLVED[/bold red]"

            cat_str = item.analysis.category.value if item.analysis else "N/A (Control)"
            token_str = (
                f"{item.token_stats.token_savings_pct:.1f}% "
                f"({item.token_stats.raw_chars:,} -> {item.token_stats.pruned_chars:,} chars)"
                if item.token_stats and item.token_stats.raw_chars > 0
                else "—"
            )
            if item.final_status == "HEALED":
                action_str = f"Patched {item.test_file}"
            elif item.final_status == "APP_BUG" and item.bug_report_path:
                action_str = item.bug_report_path
            elif item.final_status == "PASSED":
                action_str = "No intervention required"
            else:
                action_str = "Rolled back after max retries"

            details_table.add_row(
                escape(item.test_name),
                init_badge,
                final_badge,
                escape(cat_str),
                escape(token_str),
                escape(action_str),
            )

        self.console.print()
        self.console.print(details_table)

        kpi_table = Table(
            title="Playwright Self-Heal Executive Summary",
            box=ROUNDED,
            header_style="bold magenta",
        )
        kpi_table.add_column("Total Tests", justify="center", style="bold white")
        kpi_table.add_column("Passed", justify="center", style="bold green")
        kpi_table.add_column("Auto-Healed", justify="center", style="bold cyan")
        kpi_table.add_column("True App Bugs", justify="center", style="bold red")
        kpi_table.add_column("Inference Mode", justify="center", style="bold blue")
        kpi_table.add_column("Tokens Saved", justify="center", style="bold yellow")

        tokens_saved_label = (
            f"~{summary.total_tokens_saved:,} tokens "
            f"({summary.avg_token_savings_pct:.1f}% DOM reduction)"
        )
        kpi_table.add_row(
            str(summary.total_tests),
            str(summary.passed_initially),
            str(summary.auto_healed),
            str(summary.true_app_bugs),
            summary.inference_mode,
            tokens_saved_label,
        )
        self.console.print()
        self.console.print(kpi_table)

    @staticmethod
    def write_github_step_summary(summary: SuiteSummary) -> Path | None:
        """Append Markdown summary report to $GITHUB_STEP_SUMMARY if running in GitHub Actions."""
        summary_path_str = os.environ.get("GITHUB_STEP_SUMMARY", "").strip()
        if not summary_path_str:
            return None

        summary_path = Path(summary_path_str)
        if summary.collection_error:
            markdown_payload = (
                "## ❌ Playwright Self-Heal — Pytest Collection / Execution Error\n\n"
                "```text\n"
                f"{summary.collection_error}\n"
                "```\n"
            )
            summary_path.parent.mkdir(parents=True, exist_ok=True)
            with summary_path.open("a", encoding="utf-8") as handle:
                handle.write(markdown_payload)
            return summary_path

        lines: list[str] = [
            "## 🎭 Playwright Self-Heal — CI Execution & RCA Summary",
            "",
            "| Total Tests | Passed (Control) | Auto-Healed | True App Bugs | Inference Mode | Avg DOM Token Savings |",
            "| :---: | :---: | :---: | :---: | :---: | :---: |",
            (
                f"| **{summary.total_tests}** | **{summary.passed_initially}** | "
                f"**{summary.auto_healed}** | **{summary.true_app_bugs}** | "
                f"`{summary.inference_mode}` | "
                f"**{summary.avg_token_savings_pct:.1f}% (~{summary.total_tokens_saved:,} tokens)** |"
            ),
            "",
            "### Test-Level Breakdown",
            "",
            "| Test Name | Initial | Final Outcome | RCA Classification | Token Savings | Artifact / Action |",
            "| :--- | :---: | :---: | :---: | :---: | :--- |",
        ]

        for item in summary.outcomes:
            cat = f"`{item.analysis.category.value}`" if item.analysis else "`CONTROL`"
            tok = (
                f"`{item.token_stats.token_savings_pct:.1f}%`"
                if item.token_stats and item.token_stats.raw_chars > 0
                else "`—`"
            )
            artifact = item.bug_report_path or item.test_file
            lines.append(
                f"| `{item.test_name}` | `{item.initial_status}` | "
                f"**`{item.final_status}`** | {cat} | {tok} | `{artifact}` |"
            )

        for item in summary.outcomes:
            if item.final_status == "HEALED" and item.unified_diff:
                lines.extend(
                    [
                        "",
                        f"### 🟢 Healed Diff: `{item.test_name}`",
                        "```diff",
                        item.unified_diff.strip(),
                        "```",
                    ]
                )
            elif item.final_status == "APP_BUG" and item.bug_report_path:
                lines.extend(
                    [
                        "",
                        f"### 🚨 Application Defect Detected: `{item.test_name}`",
                        f"- **Category**: `{item.analysis.category.value if item.analysis else 'BACKEND_API_ERROR'}`",
                        f"- **Diagnosis**: {item.analysis.root_cause if item.analysis else ''}",
                        f"- **Bug Report**: `{item.bug_report_path}`",
                    ]
                )

        lines.append("")
        markdown_payload = "\n".join(lines)
        summary_path.parent.mkdir(parents=True, exist_ok=True)
        with summary_path.open("a", encoding="utf-8") as handle:
            handle.write(markdown_payload)
        return summary_path
