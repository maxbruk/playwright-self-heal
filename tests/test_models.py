"""Unit tests for strict Pydantic v2 models in playwright_heal.models."""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from playwright_heal.models import (
    BugReport,
    FailureAnalysis,
    FailureCategory,
    PatchPlan,
    TokenReductionStats,
)


def test_failure_category_enum_values() -> None:
    assert FailureCategory.UI_SELECTOR_DRIFT == "UI_SELECTOR_DRIFT"
    assert FailureCategory.FLAKY_TIMEOUT == "FLAKY_TIMEOUT"
    assert FailureCategory.BACKEND_API_ERROR == "BACKEND_API_ERROR"
    assert FailureCategory.BUSINESS_LOGIC_BUG == "BUSINESS_LOGIC_BUG"
    assert FailureCategory.ASSERTION_FAIL == "ASSERTION_FAIL"


def test_failure_analysis_valid_and_confidence_bounds() -> None:
    analysis = FailureAnalysis(
        category=FailureCategory.UI_SELECTOR_DRIFT,
        confidence_score=0.95,
        summary="Button ID drifted from legacy selector to data-test attribute.",
        root_cause="DOM button has data-test='add-to-cart-sauce-labs-backpack' instead of drifted ID.",
        is_app_bug=False,
        suggested_locator='[data-test="add-to-cart-sauce-labs-backpack"]',
    )
    assert analysis.category is FailureCategory.UI_SELECTOR_DRIFT
    assert analysis.is_app_bug is False
    assert analysis.suggested_locator == '[data-test="add-to-cart-sauce-labs-backpack"]'

    with pytest.raises(ValidationError):
        FailureAnalysis(
            category=FailureCategory.BACKEND_API_ERROR,
            confidence_score=1.4,  # Out of bounds (> 1.0)
            summary="Server crashed with HTTP 500.",
            root_cause="Database connection pool exhausted during checkout.",
            is_app_bug=True,
        )

    with pytest.raises(ValidationError):
        FailureAnalysis(
            category=FailureCategory.BACKEND_API_ERROR,
            confidence_score=-0.1,  # Out of bounds (< 0.0)
            summary="Server crashed with HTTP 500.",
            root_cause="Database connection pool exhausted during checkout.",
            is_app_bug=True,
        )


def test_patch_plan_validation() -> None:
    plan = PatchPlan(
        can_heal=True,
        target_file="demo_tests/test_inventory_add_to_cart.py",
        old_snippet='page.locator("button#add-to-cart-sauce-labs-backpack_drifted_id").click()',
        new_snippet='page.locator(\'[data-test="add-to-cart-sauce-labs-backpack"]\').click()',
        explanation="Replace drifted ID selector with stable data-test attribute.",
    )
    assert plan.can_heal is True
    assert "data-test" in plan.new_snippet


def test_bug_report_strict_severity_literal() -> None:
    report = BugReport(
        title="HTTP 500 Internal Server Error on Checkout Step One",
        severity="CRITICAL",
        affected_endpoint_or_screen="https://www.saucedemo.com/checkout-step-one.html",
        steps_to_reproduce=["Log in as standard_user", "Add item to cart", "Proceed to checkout"],
        expected_result="HTTP 200 OK with shipping form rendered",
        actual_result="HTTP 500 Internal Server Error",
        technical_diagnostics="Route fulfilled with status 500",
    )
    assert report.severity == "CRITICAL"

    with pytest.raises(ValidationError):
        BugReport(
            title="Invalid Severity Level Test",
            severity="BLOCKER",  # type: ignore[arg-type]
            affected_endpoint_or_screen="/checkout",
            steps_to_reproduce=["Step 1"],
            expected_result="Expected",
            actual_result="Actual",
            technical_diagnostics="Diagnostics text",
        )


def test_token_reduction_stats_calculations() -> None:
    stats = TokenReductionStats(
        raw_chars=84200,
        pruned_chars=2150,
        token_savings_pct=97.4,
    )
    assert stats.raw_tokens_est == 21050
    assert stats.pruned_tokens_est == 537
    assert stats.tokens_saved_est == 20513
    assert stats.format_log() == (
        "Raw DOM: 84,200 chars -> Pruned: 2,150 chars (97.4% token reduction)"
    )
