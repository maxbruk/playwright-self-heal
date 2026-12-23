"""Offline unit tests for LLMRootCauseEngine, FailureCollector, SelfHealingRunner, Reporter, and CLI."""

from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import httpx
import litellm
import pytest

from playwright_heal import cli, pytest_plugin
from playwright_heal.analyzer import LLMRootCauseEngine
from playwright_heal.collector import FailureCollector
from playwright_heal.models import (
    FailureCategory,
    FailureManifest,
    NetworkEvent,
    PatchPlan,
    SuiteSummary,
    TokenReductionStats,
)
from playwright_heal.patcher import CodePatcher
from playwright_heal.reporter import HealingReporter
from playwright_heal.runner import SelfHealingRunner


def _make_manifest(
    *,
    nodeid: str = "suite/test_demo.py::test_flow[chromium]",
    test_file: str = "suite/test_demo.py",
    current_url: str = "https://app.example.com/checkout",
    pruned_dom: str = '<button data-test="submit-order">Submit</button>',
    test_source: str = 'def test_flow(page):\n    page.locator("#old-submit").click()\n    assert True is not False\n',
    traceback: str = "TimeoutError: Locator.click timeout",
    network_logs: list[NetworkEvent] | None = None,
    console_logs: list[str] | None = None,
) -> FailureManifest:
    return FailureManifest(
        test_name=nodeid.split("::")[-1],
        nodeid=nodeid,
        test_file=test_file,
        current_url=current_url,
        error_message="Test failed",
        traceback=traceback,
        test_source=test_source,
        pruned_dom=pruned_dom,
        token_stats=TokenReductionStats(raw_chars=2000, pruned_chars=100, token_savings_pct=95.0),
        network_logs=network_logs or [],
        console_logs=console_logs or [],
    )


def test_collector_isolates_same_named_tests_across_files(tmp_path: Path) -> None:
    collector = FailureCollector(artifact_root=tmp_path)
    m1 = collector.save_failure_artifact(
        test_name="test_login",
        nodeid="suite_a/test_auth.py::test_login[chromium]",
        test_file="suite_a/test_auth.py",
        line_number=5,
        current_url="https://a.example.com",
        error_message="Err A",
        traceback_text="Trace A",
        test_source="def test_login(): pass",
        raw_dom="<div>A</div>",
    )
    m2 = collector.save_failure_artifact(
        test_name="test_login",
        nodeid="suite_b/test_auth.py::test_login[chromium]",
        test_file="suite_b/test_auth.py",
        line_number=5,
        current_url="https://b.example.com",
        error_message="Err B",
        traceback_text="Trace B",
        test_source="def test_login(): pass",
        raw_dom="<div>B</div>",
    )

    loaded_1 = collector.load_manifest(m1.nodeid)
    loaded_2 = collector.load_manifest(m2.nodeid)
    assert loaded_1 is not None
    assert loaded_1.current_url == "https://a.example.com"
    assert loaded_2 is not None
    assert loaded_2.current_url == "https://b.example.com"
    assert len(collector.list_manifests()) == 2


def test_analyzer_distinguishes_same_origin_5xx_from_third_party_5xx(monkeypatch: Any) -> None:
    engine = LLMRootCauseEngine(model_name="ollama/llama3.2")
    monkeypatch.setattr(engine, "_resolve_active_model", lambda: None)

    # 1. Same-origin 503 -> must trigger BACKEND_API_ERROR + is_app_bug=True
    same_origin_manifest = _make_manifest(
        network_logs=[
            NetworkEvent(
                url="https://app.example.com/api/checkout",
                method="POST",
                status=503,
                status_text="Service Unavailable",
                response_body='{"error": "Upstream down"}',
            )
        ]
    )
    app_bug_analysis = engine.analyze_failure(same_origin_manifest)
    assert app_bug_analysis.category == FailureCategory.BACKEND_API_ERROR
    assert app_bug_analysis.is_app_bug is True

    # 2. Third-party analytics 500 + generic Chrome console message -> must NOT block UI selector drift
    third_party_manifest = _make_manifest(
        network_logs=[
            NetworkEvent(
                url="https://analytics.vendor.io/collect",
                method="POST",
                status=500,
                status_text="Internal Server Error",
            )
        ],
        console_logs=[
            "[ERROR] Failed to load resource: the server responded with a status of 500 (Internal Server Error)"
        ],
    )
    drift_analysis = engine.analyze_failure(third_party_manifest)
    assert drift_analysis.category == FailureCategory.UI_SELECTOR_DRIFT
    assert drift_analysis.is_app_bug is False
    assert drift_analysis.suggested_locator == '[data-test="submit-order"]'


@pytest.mark.parametrize(
    ("requested", "expected"),
    [
        ("example:large", "ollama/example:large"),
        ("example", "ollama/example:latest"),
        ("example:missing", None),
        ("llama3.2", None),
        ("auto", "ollama/example:small"),
    ],
)
def test_ollama_respects_requested_tag_and_reports_inference(
    monkeypatch: pytest.MonkeyPatch, requested: str, expected: str | None
) -> None:
    names = ["example:small", "example:large", "example:latest"]
    tags = httpx.Response(200, json={"models": [{"name": name} for name in names]})
    monkeypatch.setattr(httpx.Client, "get", lambda self, url: tags)
    calls: list[str] = []

    def complete(**kwargs: Any) -> SimpleNamespace:
        calls.append(kwargs["model"])
        content = json.dumps(
            {
                "category": "UI_SELECTOR_DRIFT",
                "confidence_score": 0.95,
                "summary": "Submit changed.",
                "root_cause": "Old selector is absent.",
                "is_app_bug": False,
                "suggested_locator": '[data-test="submit-order"]',
            }
        )
        return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=content))])

    monkeypatch.setattr(litellm, "completion", complete)
    engine = LLMRootCauseEngine(f"ollama/{requested}")
    engine.analyze_failure(_make_manifest())
    assert calls == ([expected] if expected else [])
    assert engine.last_inference_source == ("litellm" if expected else "heuristic")
    assert engine.last_inference_model == expected


def test_analyzer_litellm_prompt_fencing_and_malformed_fallback(monkeypatch: Any) -> None:
    engine = LLMRootCauseEngine(model_name="openai/gpt-4o-mini")
    monkeypatch.setattr(engine, "_resolve_active_model", lambda: "openai/gpt-4o-mini")

    captured_prompts: list[list[dict[str, str]]] = []

    class _Msg:
        def __init__(self, content: str) -> None:
            self.content = content

    class _Choice:
        def __init__(self, content: str) -> None:
            self.message = _Msg(content)

    class _Resp:
        def __init__(self, content: str) -> None:
            self.choices = [_Choice(content)]

    # 1. Valid JSON response wrapped in <think> + checks prompt delimiter fencing
    def _mock_valid_completion(**kwargs: Any) -> _Resp:
        captured_prompts.append(kwargs["messages"])
        payload = {
            "category": "UI_SELECTOR_DRIFT",
            "confidence_score": 0.94,
            "summary": "Submit selector drifted.",
            "root_cause": "DOM uses data-test='submit-order'.",
            "is_app_bug": False,
            "suggested_locator": '[data-test="submit-order"]',
        }
        return _Resp(f"<think>internal</think>\n{json.dumps(payload)}")

    monkeypatch.setattr(litellm, "completion", _mock_valid_completion)
    manifest = _make_manifest()
    res = engine.analyze_failure(manifest)

    assert res.category == FailureCategory.UI_SELECTOR_DRIFT
    assert engine.last_inference_source == "litellm"
    user_msg = captured_prompts[0][1]["content"]
    assert "<untrusted_page_data>" in user_msg
    assert "</untrusted_page_data>" in user_msg

    # 2. Malformed JSON from LLM falls back cleanly to heuristic engine
    monkeypatch.setattr(litellm, "completion", lambda **kwargs: _Resp("not valid json {{{"))
    fallback_res = engine.analyze_failure(manifest)
    assert fallback_res.category == FailureCategory.UI_SELECTOR_DRIFT
    assert engine.last_inference_source == "heuristic"


def test_runner_preserves_parametrized_nodeids_and_rolls_back_on_unresolved(
    tmp_path: Path,
    monkeypatch: Any,
) -> None:
    test_dir = tmp_path / "suite"
    test_dir.mkdir()
    test_file = test_dir / "test_param.py"
    original_code = (
        "def test_item(page, item):\n"
        '    page.locator("#old-submit").click()\n'
        "    assert item is not None\n"
    )
    test_file.write_text(original_code, encoding="utf-8")

    artifact_dir = tmp_path / ".artifacts"
    collector = FailureCollector(artifact_root=artifact_dir)
    nodeid_a = f"{test_file.as_posix()}::test_item[alpha]"
    nodeid_b = f"{test_file.as_posix()}::test_item[beta]"

    runner = SelfHealingRunner(
        target_dir=test_dir,
        max_attempts=2,
        artifact_root=artifact_dir,
    )
    monkeypatch.setattr(runner.rca_engine, "_resolve_active_model", lambda: None)

    calls: list[str] = []
    saw_patched_file_on_rerun = False

    def _fake_pytest(target: str) -> subprocess.CompletedProcess[str]:
        nonlocal saw_patched_file_on_rerun
        calls.append(target)
        if len(calls) > 1 and '[data-test="submit-order"]' in test_file.read_text(encoding="utf-8"):
            saw_patched_file_on_rerun = True
        collector.save_failure_artifact(
            test_name="test_item",
            nodeid=nodeid_a,
            test_file=test_file.as_posix(),
            line_number=1,
            current_url="https://app.example.com",
            error_message="Timeout",
            traceback_text="TimeoutError",
            test_source=test_file.read_text(encoding="utf-8"),
            raw_dom='<button data-test="submit-order">Submit</button>',
        )
        if len(calls) == 1:
            stdout = f"{nodeid_a} FAILED [ 50%]\n{nodeid_b} PASSED [100%]\n"
            return subprocess.CompletedProcess(args=[], returncode=1, stdout=stdout, stderr="")
        return subprocess.CompletedProcess(
            args=[], returncode=1, stdout=f"{nodeid_a} FAILED\n", stderr=""
        )

    monkeypatch.setattr(runner, "_run_pytest_command", _fake_pytest)
    summary = runner.run_suite()

    assert summary.total_tests == 2
    assert summary.passed_initially == 1
    assert summary.unresolved == 1
    assert summary.max_attempts == 2
    assert summary.inference_mode == "heuristic"
    assert saw_patched_file_on_rerun is True
    failed_outcome = next(o for o in summary.outcomes if o.nodeid == nodeid_a)
    assert failed_outcome.attempts_used == 2
    assert test_file.read_text(encoding="utf-8") == original_code


def test_cli_returns_nonzero_on_pytest_collection_error(
    tmp_path: Path,
    monkeypatch: Any,
) -> None:
    artifact_dir = tmp_path / ".artifacts"
    suite_dir = tmp_path / "broken_suite"
    suite_dir.mkdir()

    def _fake_subprocess_run(*args: Any, **kwargs: Any) -> subprocess.CompletedProcess[str]:
        return subprocess.CompletedProcess(
            args=[],
            returncode=2,
            stdout="",
            stderr="SyntaxError: invalid syntax in test_broken.py",
        )

    monkeypatch.setattr(subprocess, "run", _fake_subprocess_run)

    exit_code = cli.main(["run", suite_dir.as_posix(), "--artifact-dir", artifact_dir.as_posix()])
    assert exit_code == 1

    summary_file = artifact_dir / "last_run_summary.json"
    assert summary_file.exists()
    data = json.loads(summary_file.read_text(encoding="utf-8"))
    assert "SyntaxError" in data["collection_error"]


def test_reporter_writes_github_step_summary(tmp_path: Path, monkeypatch: Any) -> None:
    summary_md = tmp_path / "step_summary.md"
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", summary_md.as_posix())

    runner = SelfHealingRunner(target_dir=tmp_path, artifact_root=tmp_path / ".art")

    summary = SuiteSummary(
        target_dir="demo_tests",
        model_name="ollama/llama3.2",
        max_attempts=3,
        inference_mode="heuristic",
        total_tests=1,
        passed_initially=1,
    )
    written = HealingReporter.write_github_step_summary(summary)
    assert written == summary_md
    content = summary_md.read_text(encoding="utf-8")
    assert "Playwright Self-Heal — CI Execution & RCA Summary" in content
    assert "`heuristic`" in content
    assert runner.model_name == "ollama/llama3.2"


def test_unit_tests_isolate_ci_github_step_summary() -> None:
    assert os.environ.get("GITHUB_STEP_SUMMARY") is None
    summary = SuiteSummary(
        target_dir="demo_tests",
        model_name="ollama/llama3.2",
        max_attempts=3,
        inference_mode="heuristic",
        total_tests=1,
        passed_initially=1,
    )
    assert HealingReporter.write_github_step_summary(summary) is None


def test_analyzer_bug_report_extracts_nested_quote_steps_and_masks_passwords(
    monkeypatch: Any,
) -> None:
    engine = LLMRootCauseEngine(model_name="ollama/llama3.2")
    monkeypatch.setattr(engine, "_resolve_active_model", lambda: None)

    manifest = _make_manifest(
        test_source=(
            "def test_checkout(page):\n"
            '    page.goto("https://app.example.com/")\n'
            '    page.locator(\'[data-test="username"]\').fill("alice")\n'
            '    page.locator(\'[data-test="password"]\').fill("TopSecret99!")\n'
            "    page.locator('[data-test=\"login-button\"]').click()\n"
        ),
        network_logs=[
            NetworkEvent(
                url="https://app.example.com/checkout",
                method="GET",
                status=500,
                status_text="Internal Server Error",
                response_body='{"error": "boom"}',
            )
        ],
    )
    analysis = engine.analyze_failure(manifest)
    report = engine.generate_bug_report(manifest, analysis)

    joined = "\n".join(report.steps_to_reproduce)
    assert "Navigate to 'https://app.example.com/'." in joined
    assert "Populate '[data-test=\"username\"]' with 'alice'." in joined
    assert "Populate '[data-test=\"password\"]' with '***'." in joined
    assert "TopSecret99!" not in joined
    assert "Click interactive element '[data-test=\"login-button\"]'." in joined


def test_pytest_plugin_captures_real_response_body_without_fabrication(
    tmp_path: Path,
    monkeypatch: Any,
) -> None:
    artifact_dir = tmp_path / ".artifacts"
    monkeypatch.setenv("PLAYWRIGHT_HEAL_ARTIFACT_DIR", artifact_dir.as_posix())

    test_file = tmp_path / "test_plugin_sample.py"
    test_file.write_text("def test_pay(page):\n    assert False\n", encoding="utf-8")

    class _FakePage:
        url = "https://shop.example.com/pay"

        @staticmethod
        def content() -> str:
            return "<html><body><button data-test='pay'>Pay</button></body></html>"

    class _WorkingResp:
        @staticmethod
        def text() -> str:
            return '{"error": "Gateway Timeout"}'

    class _BrokenResp:
        @staticmethod
        def text() -> str:
            raise RuntimeError("Response buffer evicted")

    evt_ok = NetworkEvent(url="https://shop.example.com/api/pay", method="POST", status=504)
    evt_missing = NetworkEvent(url="https://shop.example.com/api/audit", method="GET", status=500)

    class _FakeItem:
        fspath = test_file
        name = "test_pay[chromium]"
        originalname = "test_pay"
        nodeid = f"{test_file.as_posix()}::test_pay[chromium]"
        obj = None

        def __init__(self) -> None:
            self.funcargs = {"page": _FakePage()}
            self._heal_pending_responses = [(_WorkingResp(), evt_ok), (_BrokenResp(), evt_missing)]
            self._heal_console_logs = ["[ERROR] Gateway Timeout"]

    class _FakeReport:
        when = "call"
        failed = True
        longreprtext = "E   AssertionError: payment failed"

    class _FakeOutcome:
        @staticmethod
        def get_result() -> _FakeReport:
            return _FakeReport()

    fake_item = _FakeItem()
    hook = pytest_plugin.pytest_runtest_makereport(fake_item, None)  # type: ignore[arg-type]
    next(hook)
    with pytest.raises(StopIteration):
        hook.send(_FakeOutcome())

    manifest = FailureCollector(artifact_root=artifact_dir).load_manifest(fake_item.nodeid)
    assert manifest is not None
    assert len(manifest.network_logs) == 2
    assert manifest.network_logs[0].response_body == '{"error": "Gateway Timeout"}'
    assert manifest.network_logs[1].response_body == ""


def test_cli_status_analyze_and_reset_subcommands(
    tmp_path: Path,
    monkeypatch: Any,
) -> None:
    artifact_dir = tmp_path / ".artifacts"
    suite_dir = tmp_path / "suite"
    suite_dir.mkdir()
    test_file = suite_dir / "test_sample.py"
    original_code = (
        'def test_demo(page):\n    page.locator("#old").click()\n    assert True is not False\n'
    )
    test_file.write_text(original_code, encoding="utf-8")

    # Apply a patch so backups exist for `reset`
    patcher = CodePatcher(backup_dir=artifact_dir / "backups")
    patcher.apply_patch(
        PatchPlan(
            can_heal=True,
            target_file=test_file.as_posix(),
            old_snippet='page.locator("#old").click()',
            new_snippet="page.locator('[data-test=\"new\"]').click()",
            explanation="Heal drifted locator",
        )
    )
    assert '[data-test="new"]' in test_file.read_text(encoding="utf-8")

    # Persist manifest and summary + bug report for `analyze` and `status`
    collector = FailureCollector(artifact_root=artifact_dir)
    collector.save_failure_artifact(
        test_name="test_demo",
        nodeid=f"{test_file.as_posix()}::test_demo",
        test_file=test_file.as_posix(),
        line_number=1,
        current_url="https://app.example.com",
        error_message="Timeout",
        traceback_text="TimeoutError",
        test_source=original_code,
        raw_dom='<button data-test="new">New</button>',
    )
    bug_dir = artifact_dir / "bug_reports"
    bug_dir.mkdir(parents=True, exist_ok=True)
    (bug_dir / "BUG_test_demo_20260101_000000.md").write_text("# Bug", encoding="utf-8")

    summary = SuiteSummary(
        target_dir=suite_dir.as_posix(),
        model_name="ollama/llama3.2",
        total_tests=1,
        auto_healed=1,
        inference_mode="heuristic",
    )
    (artifact_dir / "last_run_summary.json").write_text(summary.model_dump_json(), encoding="utf-8")

    monkeypatch.setattr(LLMRootCauseEngine, "_resolve_active_model", lambda self: None)

    assert cli.main(["status", "--artifact-dir", artifact_dir.as_posix()]) == 0
    assert cli.main(["analyze", "--artifact-dir", artifact_dir.as_posix()]) == 0
    assert cli.main(["reset", suite_dir.as_posix(), "--artifact-dir", artifact_dir.as_posix()]) == 0
    assert test_file.read_text(encoding="utf-8") == original_code


@pytest.mark.parametrize(
    ("origin", "is_bug"),
    [
        ("https://app.example.com:443/orders", True),
        ("//app.example.com/orders", True),
        ("https://app.example.com:8443/orders", False),
        ("https://third.example.com/orders", False),
    ],
)
def test_network_origin_uses_effective_port(origin: str, is_bug: bool) -> None:
    manifest = _make_manifest(network_logs=[NetworkEvent(url=origin, status=503)])
    assert LLMRootCauseEngine("heuristic").analyze_failure(manifest).is_app_bug is is_bug


@pytest.mark.parametrize(
    ("category", "flag"),
    [
        ("UI_SELECTOR_DRIFT", True),
        ("BUSINESS_LOGIC_BUG", False),
        ("BACKEND_API_ERROR", False),
    ],
)
def test_inconsistent_model_cannot_override_defect(
    category: str, flag: bool, monkeypatch: Any
) -> None:
    engine = LLMRootCauseEngine("heuristic")
    monkeypatch.setattr(
        engine,
        "_call_litellm_json",
        lambda *_: {
            "category": category,
            "confidence_score": 0.88,
            "summary": "Conflict detected",
            "root_cause": "Model returned conflicting evidence.",
            "is_app_bug": flag,
            "suggested_locator": "#other",
        },
    )
    analysis = engine.analyze_failure(_make_manifest())
    assert analysis.is_app_bug
    assert analysis.suggested_locator is None


def test_model_path_is_bound_to_manifest_and_heuristic_scopes_test(monkeypatch: Any) -> None:
    engine = LLMRootCauseEngine("heuristic")
    manifest = _make_manifest()
    manifest.test_source += '\ndef test_other(page):\n    page.locator("#other-submit").click()\n'
    analysis = engine.analyze_failure(manifest)
    plan = engine.generate_patch_plan(manifest, analysis)
    assert "#old-submit" in plan.old_snippet
    assert "#other-submit" not in plan.old_snippet
    monkeypatch.setattr(
        engine,
        "_call_litellm_json",
        lambda *_: {
            **plan.model_dump(),
            "target_file": "test_other.py",
            "explanation": "Model path ignored",
        },
    )
    model_plan = engine.generate_patch_plan(manifest, analysis)
    assert model_plan.explanation == "Model path ignored"
    assert model_plan.target_file == manifest.test_file


def test_empty_suite_fails_closed(tmp_path: Path, monkeypatch: Any) -> None:
    runner = SelfHealingRunner(tmp_path, artifact_root=tmp_path / "out")
    monkeypatch.setattr(
        runner, "_run_pytest_command", lambda _: subprocess.CompletedProcess([], 5, "", "")
    )
    assert runner.run_suite().collection_error


def test_network_secrets_removed_before_manifest_and_prompt(tmp_path: Path) -> None:
    event = NetworkEvent(
        url="https://app.example.com/api?token=query-value",
        status=500,
        request_headers={"Authorization": "Bearer private-header", "X-Internal": "private-value"},
        request_post_data='{"user":{"password":"private-password"}}',
        response_body='{"access_token":"private-token","error":"offline"}',
    )
    collector = FailureCollector(artifact_root=tmp_path)
    manifest = collector.save_failure_artifact(
        test_name="test_flow",
        nodeid="demo.py::test_flow",
        test_file="demo.py",
        line_number=1,
        current_url="https://app.example.com",
        error_message="500",
        traceback_text="",
        test_source="def test_flow(): pass",
        raw_dom="<main/>",
        network_logs=[event],
    )
    prompt = LLMRootCauseEngine._wrap_untrusted_context(manifest)
    saved = next(tmp_path.glob("*/manifest.json")).read_text(encoding="utf-8")
    for text in (saved, prompt):
        assert "private-" not in text
        assert "query-value" not in text
        assert "offline" in text


def test_pytest_summary_lines_do_not_create_phantom_failures() -> None:
    output = (
        "case.py::test_order[a b] FAILED [100%]\n"
        "FAILED case.py::test_order[a b] - AssertionError\n"
        "FAILED case.py::test_order[a b] - AssertionError\n"
    )
    assert SelfHealingRunner._parse_pytest_outcomes(output) == {
        "case.py::test_order[a b]": "FAILED"
    }


def test_nested_pytest_root_resolves_displayed_windows_paths(tmp_path: Path) -> None:
    collector = FailureCollector(artifact_root=tmp_path)
    manifest = collector.save_failure_artifact(
        test_name="test_cart",
        nodeid="nested/tests/test_shop.py::Cart::test_cart[blue]",
        test_file="tests/test_shop.py",
        line_number=1,
        current_url="about:blank",
        error_message="failure",
        traceback_text="",
        test_source="",
        raw_dom="",
    )
    assert collector.load_manifest(r"tests\test_shop.py::Cart::test_cart[blue]") == manifest
    assert collector.load_manifest("tests/test_shop.py::Cart::test_cart[red]") is None
    assert collector.load_manifest("else/test_shop.py::Cart::test_cart[blue]") is None
