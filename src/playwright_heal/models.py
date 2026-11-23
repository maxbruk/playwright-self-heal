"""Strict Pydantic v2 schemas for LLM failure classification, patching, and defect reporting."""

from __future__ import annotations

from datetime import UTC, datetime
from enum import Enum
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator


class FailureCategory(str, Enum):
    """Taxonomy of automated end-to-end test failure causes."""

    UI_SELECTOR_DRIFT = "UI_SELECTOR_DRIFT"
    FLAKY_TIMEOUT = "FLAKY_TIMEOUT"
    BACKEND_API_ERROR = "BACKEND_API_ERROR"
    BUSINESS_LOGIC_BUG = "BUSINESS_LOGIC_BUG"
    ASSERTION_FAIL = "ASSERTION_FAIL"


class FailureAnalysis(BaseModel):
    """Structured root-cause classification produced by the RCA analyzer."""

    model_config = ConfigDict(extra="ignore", validate_assignment=True)

    category: FailureCategory = Field(
        ...,
        description="Primary taxonomy category of the test failure.",
    )
    confidence_score: float = Field(
        ...,
        ge=0.0,
        le=1.0,
        description="Diagnostic confidence score between 0.0 and 1.0.",
    )
    summary: str = Field(
        ...,
        min_length=5,
        description="Concise one-sentence summary of the failure.",
    )
    root_cause: str = Field(
        ...,
        min_length=10,
        description="In-depth technical diagnosis explaining why the test failed.",
    )
    is_app_bug: bool = Field(
        ...,
        description="True if caused by a real product/backend defect; False if test/locator drift.",
    )
    suggested_locator: str | None = Field(
        default=None,
        description="Suggested resilient Playwright locator expression when applicable.",
    )

    @field_validator("summary", "root_cause")
    @classmethod
    def strip_text(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("Field cannot be empty or whitespace only.")
        return cleaned


class PatchPlan(BaseModel):
    """Executable code patch plan for repairing drifted or flaky Playwright test code."""

    model_config = ConfigDict(extra="ignore", validate_assignment=True)

    can_heal: bool = Field(
        ...,
        description="True only if is_app_bug is False and a safe test repair exists.",
    )
    target_file: str = Field(
        ...,
        min_length=1,
        description="Path to the test file requiring modification.",
    )
    old_snippet: str = Field(
        ...,
        description="Exact lines in the target test file to replace.",
    )
    new_snippet: str = Field(
        ...,
        description="Replacement lines using resilient Playwright locators (get_by_role, data-test, etc.).",
    )
    explanation: str = Field(
        ...,
        min_length=5,
        description="Technical justification for the locator/code repair.",
    )


class BugReport(BaseModel):
    """Actionable, reproduction-ready engineering bug report for real product defects."""

    model_config = ConfigDict(extra="ignore", validate_assignment=True)

    title: str = Field(
        ...,
        min_length=5,
        description="Clear, actionable defect summary title.",
    )
    severity: Literal["CRITICAL", "HIGH", "MEDIUM", "LOW"] = Field(
        ...,
        description="Assessed business and operational severity of the defect.",
    )
    affected_endpoint_or_screen: str = Field(
        ...,
        min_length=1,
        description="HTTP endpoint URL or application screen where the defect occurred.",
    )
    steps_to_reproduce: list[str] = Field(
        ...,
        min_length=1,
        description="Ordered steps to reproduce the issue deterministically.",
    )
    expected_result: str = Field(
        ...,
        min_length=3,
        description="Expected system behavior per business contract.",
    )
    actual_result: str = Field(
        ...,
        min_length=3,
        description="Actual observed failure behavior and HTTP/UI error state.",
    )
    technical_diagnostics: str = Field(
        ...,
        min_length=5,
        description="Stack trace, HTTP status, payload diagnostics, and cURL reproduction details.",
    )


class TokenReductionStats(BaseModel):
    """Telemetry metrics measuring DOM pruning efficiency and LLM token reduction."""

    model_config = ConfigDict(extra="ignore", validate_assignment=True)

    raw_chars: int = Field(..., ge=0, description="Character count of raw HTML DOM snapshot.")
    pruned_chars: int = Field(..., ge=0, description="Character count of pruned HTML DOM snapshot.")
    token_savings_pct: float = Field(
        ...,
        ge=0.0,
        le=100.0,
        description="Percentage reduction in character/token payload.",
    )

    @property
    def raw_tokens_est(self) -> int:
        """Estimated raw token count (~4 chars/token)."""
        return max(1, self.raw_chars // 4) if self.raw_chars > 0 else 0

    @property
    def pruned_tokens_est(self) -> int:
        """Estimated pruned token count (~4 chars/token)."""
        return max(1, self.pruned_chars // 4) if self.pruned_chars > 0 else 0

    @property
    def tokens_saved_est(self) -> int:
        """Estimated tokens saved by DOM pruning."""
        return max(0, self.raw_tokens_est - self.pruned_tokens_est)

    def format_log(self) -> str:
        """Format human-readable compression telemetry log string."""
        return (
            f"Raw DOM: {self.raw_chars:,} chars -> "
            f"Pruned: {self.pruned_chars:,} chars "
            f"({self.token_savings_pct:.1f}% token reduction)"
        )


class NetworkEvent(BaseModel):
    """Captured HTTP request/response event during Playwright test execution."""

    model_config = ConfigDict(extra="ignore")

    url: str
    method: str = "GET"
    status: int
    status_text: str = ""
    resource_type: str = "document"
    request_headers: dict[str, str] = Field(default_factory=dict)
    request_post_data: str | None = None
    response_body: str = ""
    timestamp: str = Field(default_factory=lambda: datetime.now(UTC).isoformat())


class FailureManifest(BaseModel):
    """Complete failure context persisted in .heal_artifacts/<test_name>/manifest.json."""

    model_config = ConfigDict(extra="ignore")

    test_name: str
    nodeid: str
    test_file: str
    line_number: int = 1
    current_url: str = ""
    error_message: str = ""
    traceback: str = ""
    test_source: str = ""
    raw_dom_path: str = ""
    pruned_dom_path: str = ""
    pruned_dom: str = ""
    token_stats: TokenReductionStats
    network_logs: list[NetworkEvent] = Field(default_factory=list)
    console_logs: list[str] = Field(default_factory=list)
    captured_at: str = Field(default_factory=lambda: datetime.now(UTC).isoformat())


class TestHealingOutcome(BaseModel):
    """Result record for a single test processed by the self-healing runner."""

    model_config = ConfigDict(extra="ignore")

    test_name: str
    nodeid: str
    test_file: str
    initial_status: Literal["PASSED", "FAILED"]
    final_status: Literal["PASSED", "HEALED", "APP_BUG", "UNRESOLVED"]
    attempts_used: int = 0
    analysis: FailureAnalysis | None = None
    patch_plan: PatchPlan | None = None
    unified_diff: str = ""
    bug_report_path: str | None = None
    github_issue_url: str | None = None
    token_stats: TokenReductionStats | None = None
    inference_source: Literal["litellm", "heuristic", "none"] = "none"


class SuiteSummary(BaseModel):
    """Aggregated suite execution and self-healing telemetry."""

    model_config = ConfigDict(extra="ignore")

    target_dir: str
    model_name: str
    max_attempts: int = 3
    inference_mode: Literal["litellm", "heuristic", "mixed", "none"] = "none"
    collection_error: str | None = None
    total_tests: int = 0
    passed_initially: int = 0
    auto_healed: int = 0
    true_app_bugs: int = 0
    unresolved: int = 0
    total_raw_chars: int = 0
    total_pruned_chars: int = 0
    avg_token_savings_pct: float = 0.0
    total_tokens_saved: int = 0
    outcomes: list[TestHealingOutcome] = Field(default_factory=list)
    started_at: str = Field(default_factory=lambda: datetime.now(UTC).isoformat())
    completed_at: str = Field(default_factory=lambda: datetime.now(UTC).isoformat())
