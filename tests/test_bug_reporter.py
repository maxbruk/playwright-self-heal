"""Unit tests for BugReportGenerator secret redaction, shell escaping, and GitHub Issue dedup."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import httpx

from playwright_heal.bug_reporter import BugReportGenerator
from playwright_heal.models import (
    BugReport,
    FailureAnalysis,
    FailureCategory,
    FailureManifest,
    NetworkEvent,
    TokenReductionStats,
)


def _sample_manifest_and_analysis() -> tuple[FailureManifest, FailureAnalysis, BugReport]:
    manifest = FailureManifest(
        test_name="test_checkout_api",
        nodeid="demo_tests/test_backend_failure.py::test_checkout_api[chromium]",
        test_file="demo_tests/test_backend_failure.py",
        current_url="https://app.example.com/checkout",
        error_message="AssertionError: HTTP 500",
        traceback="assert 500 == 200",
        test_source="assert status == 200",
        pruned_dom='<button data-test="checkout">Checkout</button>',
        token_stats=TokenReductionStats(raw_chars=1000, pruned_chars=100, token_savings_pct=90.0),
        network_logs=[
            NetworkEvent(
                url="https://app.example.com/api/checkout?item='quoted'",
                method="POST",
                status=500,
                status_text="Internal Server Error",
                resource_type="fetch",
                request_headers={
                    "Authorization": "Bearer super_secret_jwt_123",
                    "Cookie": "sessionid=topsecret_cookie",
                    "X-API-Key": "key_999",
                    "Content-Type": "application/json",
                },
                request_post_data='{"user": "alice", "password": "MyPassword123!", "token": "tok_abc"}',
                response_body='{"error": "DB failure"}',
            )
        ],
    )
    analysis = FailureAnalysis(
        category=FailureCategory.BACKEND_API_ERROR,
        confidence_score=0.98,
        summary="Checkout API returned HTTP 500.",
        root_cause="Database connection dropped during checkout POST.",
        is_app_bug=True,
    )
    report = BugReport(
        title="Checkout API HTTP 500",
        severity="CRITICAL",
        affected_endpoint_or_screen="https://app.example.com/api/checkout",
        steps_to_reproduce=["Login", "Submit checkout"],
        expected_result="HTTP 200 OK",
        actual_result="HTTP 500 Internal Server Error",
        technical_diagnostics="HTTP 500 captured on /api/checkout",
    )
    return manifest, analysis, report


def test_build_curl_command_redacts_secrets_and_shell_escapes() -> None:
    manifest, _, _ = _sample_manifest_and_analysis()
    curl = BugReportGenerator.build_curl_command(manifest.network_logs[0])

    assert "super_secret_jwt_123" not in curl
    assert "topsecret_cookie" not in curl
    assert "key_999" not in curl
    assert "MyPassword123!" not in curl
    assert "tok_abc" not in curl
    assert "<REDACTED>" in curl
    assert "application/json" in curl
    # Single quote in URL must be safely POSIX shell-escaped via shlex.quote
    assert "'\"'\"'" in curl


def test_write_report_skips_github_when_opt_in_disabled(
    tmp_path: Path,
    monkeypatch: Any,
) -> None:
    monkeypatch.setenv("GITHUB_TOKEN", "ghp_dummy")
    monkeypatch.setenv("GITHUB_REPOSITORY", "owner/repo")

    called = False

    def _fail_if_called(*args: Any, **kwargs: Any) -> Any:
        nonlocal called
        called = True
        raise AssertionError("GitHub API should not be called when create_github_issue=False")

    monkeypatch.setattr(httpx.Client, "get", _fail_if_called)
    monkeypatch.setattr(httpx.Client, "post", _fail_if_called)

    manifest, analysis, report = _sample_manifest_and_analysis()
    generator = BugReportGenerator(output_dir=tmp_path)
    report_path, gh_url = generator.write_report(
        report,
        analysis,
        manifest,
        create_github_issue=False,
    )

    assert report_path.exists()
    assert gh_url is None
    assert called is False


def test_create_github_issue_deduplicates_and_creates_when_missing(
    tmp_path: Path,
    monkeypatch: Any,
) -> None:
    monkeypatch.setenv("GITHUB_TOKEN", "ghp_dummy")
    monkeypatch.setenv("GITHUB_REPOSITORY", "owner/repo")
    manifest, analysis, report = _sample_manifest_and_analysis()

    class _MockResponse:
        def __init__(self, status_code: int, payload: Any) -> None:
            self.status_code = status_code
            self._payload = payload
            self.text = str(payload)

        def json(self) -> Any:
            return self._payload

    # 1. Existing open issue matches nodeid -> returns existing URL without POST
    post_calls: list[dict[str, Any]] = []

    def _mock_get_existing(self: Any, url: str, **kwargs: Any) -> _MockResponse:
        return _MockResponse(
            200,
            [
                {
                    "title": "Existing bug",
                    "body": f"Failing node: {manifest.nodeid}",
                    "html_url": "https://github.com/owner/repo/issues/42",
                }
            ],
        )

    def _mock_post(self: Any, url: str, **kwargs: Any) -> _MockResponse:
        post_calls.append(kwargs)
        return _MockResponse(201, {"html_url": "https://github.com/owner/repo/issues/99"})

    monkeypatch.setattr(httpx.Client, "get", _mock_get_existing)
    monkeypatch.setattr(httpx.Client, "post", _mock_post)

    generator = BugReportGenerator(output_dir=tmp_path)
    _, existing_url = generator.write_report(
        report,
        analysis,
        manifest,
        create_github_issue=True,
    )
    assert existing_url == "https://github.com/owner/repo/issues/42"
    assert len(post_calls) == 0

    # 2. No matching open issue -> creates a new GitHub Issue
    monkeypatch.setattr(httpx.Client, "get", lambda self, url, **kwargs: _MockResponse(200, []))
    _, new_url = generator.write_report(
        report,
        analysis,
        manifest,
        create_github_issue=True,
    )
    assert new_url == "https://github.com/owner/repo/issues/99"
    assert len(post_calls) == 1
