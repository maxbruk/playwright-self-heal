"""Rich CLI entrypoint for playwright-self-heal (run, analyze, status, reset)."""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

from dotenv import load_dotenv
from rich.box import ROUNDED
from rich.panel import Panel
from rich.table import Table

from playwright_heal import __version__
from playwright_heal.analyzer import LLMRootCauseEngine
from playwright_heal.collector import DEFAULT_ARTIFACT_ROOT, FailureCollector
from playwright_heal.models import SuiteSummary
from playwright_heal.patcher import CodePatcher
from playwright_heal.reporter import HealingReporter, get_utf8_console
from playwright_heal.runner import SelfHealingRunner


def build_parser() -> argparse.ArgumentParser:
    """Construct the CLI argument parser with subcommands: run, analyze, status, reset."""
    parser = argparse.ArgumentParser(
        prog="playwright-heal",
        description=(
            "Closed-loop AI Root Cause Analysis & Self-Healing test runner for Playwright."
        ),
    )
    parser.add_argument(
        "--version",
        action="version",
        version=f"%(prog)s {__version__}",
    )

    subparsers = parser.add_subparsers(dest="command", required=False)

    # 1. `run` command
    run_parser = subparsers.add_parser(
        "run",
        help="Execute Playwright test suite with closed-loop self-healing and defect triage.",
    )
    run_parser.add_argument(
        "target",
        nargs="?",
        default="demo_tests/",
        help="Path to the target pytest directory or test file (default: demo_tests/).",
    )
    run_parser.add_argument(
        "--model",
        default=None,
        help=(
            "Use heuristic to skip model discovery, or a LiteLLM model identifier (overrides PLAYWRIGHT_HEAL_MODEL, "
            "defaults to ollama/llama3.2 with local Ollama model auto-discovery)."
        ),
    )
    run_parser.add_argument(
        "--max-attempts",
        type=int,
        default=3,
        help="Maximum self-healing retry attempts per drifted test (default: 3).",
    )
    run_parser.add_argument(
        "--artifact-dir",
        default=DEFAULT_ARTIFACT_ROOT.as_posix(),
        help="Directory for storing DOM snapshots, manifests, and bug reports.",
    )
    run_parser.add_argument(
        "--fail-on-app-bug",
        action="store_true",
        help="Return non-zero exit code if an application bug or unresolved test is found.",
    )
    run_parser.add_argument(
        "--create-github-issue",
        action="store_true",
        help="Opt in to creating deduplicated GitHub Issues for detected application bugs.",
    )

    # 2. `analyze` command
    analyze_parser = subparsers.add_parser(
        "analyze",
        help="Analyze existing failure manifests in .heal_artifacts/ without re-running tests.",
    )
    analyze_parser.add_argument(
        "--artifact-dir",
        default=DEFAULT_ARTIFACT_ROOT.as_posix(),
        help="Artifact directory containing captured failure manifests.",
    )
    analyze_parser.add_argument(
        "--model",
        default=None,
        help="LiteLLM model identifier (overrides PLAYWRIGHT_HEAL_MODEL env var).",
    )

    # 3. `status` command
    status_parser = subparsers.add_parser(
        "status",
        help="Display the summary table and bug report paths from the most recent healing run.",
    )
    status_parser.add_argument(
        "--artifact-dir",
        default=DEFAULT_ARTIFACT_ROOT.as_posix(),
        help="Artifact directory to inspect.",
    )

    # 4. `reset` command
    reset_parser = subparsers.add_parser(
        "reset",
        help="Restore patched test files from .heal_artifacts/backups/ to their original state.",
    )
    reset_parser.add_argument(
        "target",
        nargs="?",
        default="demo_tests/",
        help="Target test directory to restore (default: demo_tests/).",
    )
    reset_parser.add_argument(
        "--artifact-dir",
        default=DEFAULT_ARTIFACT_ROOT.as_posix(),
        help="Artifact directory containing backups.",
    )

    return parser


def handle_run(args: argparse.Namespace) -> int:
    """Execute the `playwright-heal run` subcommand."""
    env_create_issues = os.environ.get("PLAYWRIGHT_HEAL_CREATE_ISSUES", "").strip().lower() in {
        "1",
        "true",
        "yes",
    }
    create_issue = bool(args.create_github_issue or env_create_issues)
    runner = SelfHealingRunner(
        target_dir=Path(args.target),
        model_name=args.model,
        max_attempts=args.max_attempts,
        artifact_root=Path(args.artifact_dir),
        create_github_issue=create_issue,
    )
    summary = runner.run_suite()
    if summary.collection_error:
        return 1
    if args.fail_on_app_bug and (summary.true_app_bugs > 0 or summary.unresolved > 0):
        return 1
    return 0


def handle_analyze(args: argparse.Namespace) -> int:
    """Execute the `playwright-heal analyze` subcommand."""
    console = get_utf8_console()
    reporter = HealingReporter(console=console)
    collector = FailureCollector(artifact_root=Path(args.artifact_dir))
    rca_engine = LLMRootCauseEngine(model_name=args.model)

    manifests = collector.list_manifests()
    if not manifests:
        console.print(
            Panel(
                f"[yellow]No failure manifests found in '{args.artifact_dir}'. "
                "Run `playwright-heal run demo_tests/` first.[/yellow]",
                title="Analyze Artifacts",
                border_style="yellow",
                box=ROUNDED,
            )
        )
        return 0

    for manifest in manifests:
        analysis = rca_engine.analyze_failure(manifest)
        reporter.print_original_failure(manifest, analysis)

    return 0


def handle_status(args: argparse.Namespace) -> int:
    """Execute the `playwright-heal status` subcommand."""
    console = get_utf8_console()
    reporter = HealingReporter(console=console)
    artifact_dir = Path(args.artifact_dir)
    summary_file = artifact_dir / "last_run_summary.json"

    if not summary_file.exists():
        console.print(
            Panel(
                f"[yellow]No run summary found at '{summary_file.as_posix()}'. "
                "Execute `playwright-heal run demo_tests/` first.[/yellow]",
                title="Playwright Self-Heal Status",
                border_style="yellow",
                box=ROUNDED,
            )
        )
        return 0

    summary = SuiteSummary.model_validate_json(summary_file.read_text(encoding="utf-8"))
    reporter.print_summary_table(summary)

    bug_reports = sorted((artifact_dir / "bug_reports").glob("BUG_*.md"))
    if bug_reports:
        bug_table = Table(
            title="Generated Engineering Bug Reports",
            box=ROUNDED,
            header_style="bold red",
        )
        bug_table.add_column("Report File", style="yellow")
        bug_table.add_column("Size (Bytes)", justify="right", style="cyan")
        for report_file in bug_reports:
            bug_table.add_row(report_file.as_posix(), f"{report_file.stat().st_size:,}")
        console.print()
        console.print(bug_table)

    return 0


def handle_reset(args: argparse.Namespace) -> int:
    """Restore patched test files in target directory from backups."""
    console = get_utf8_console()
    target_dir = Path(args.target)
    backup_dir = Path(args.artifact_dir) / "backups"
    patcher = CodePatcher(backup_dir=backup_dir)
    restored = patcher.restore_all_backups(target_dir=target_dir)

    msg = (
        f"[green]Restored {len(restored)} test file(s): {', '.join(restored)}[/green]"
        if restored
        else "[yellow]No backup files needed restoration.[/yellow]"
    )
    console.print(
        Panel(
            msg,
            title="Playwright Self-Heal Reset",
            border_style="cyan",
            box=ROUNDED,
        )
    )
    return 0


def main(argv: list[str] | None = None) -> int:
    """CLI entrypoint registered in pyproject.toml."""
    load_dotenv()
    parser = build_parser()
    parsed_args = parser.parse_args(argv)

    command = parsed_args.command
    if command == "run":
        return handle_run(parsed_args)
    if command == "analyze":
        return handle_analyze(parsed_args)
    if command == "status":
        return handle_status(parsed_args)
    if command == "reset":
        return handle_reset(parsed_args)

    parser.print_help()
    return 0


if __name__ == "__main__":
    sys.exit(main())
