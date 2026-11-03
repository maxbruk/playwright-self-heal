"""Unit tests for CodePatcher AST validation, assertion guard, diffing, and rollback."""

from __future__ import annotations

from pathlib import Path

import pytest

from playwright_heal.models import PatchPlan
from playwright_heal.patcher import CodePatcher, PatchValidationError

SAMPLE_TEST_CODE = """from playwright.sync_api import Page, expect


def test_sample_cart(page: Page) -> None:
    page.goto("https://www.saucedemo.com/")
    page.locator("button#add-to-cart-sauce-labs-backpack_drifted_id").click()
    expect(page.locator('[data-test="shopping-cart-badge"]')).to_have_text("1")
    assert page.url.endswith("inventory.html")
"""


def test_patcher_applies_valid_locator_patch_and_generates_diff(tmp_path: Path) -> None:
    test_file = tmp_path / "test_sample.py"
    test_file.write_text(SAMPLE_TEST_CODE, encoding="utf-8")

    patcher = CodePatcher(backup_dir=tmp_path / "backups")
    plan = PatchPlan(
        can_heal=True,
        target_file=test_file.as_posix(),
        old_snippet='page.locator("button#add-to-cart-sauce-labs-backpack_drifted_id").click()',
        new_snippet='page.locator(\'[data-test="add-to-cart-sauce-labs-backpack"]\').click()',
        explanation="Use resilient data-test attribute.",
    )

    result = patcher.apply_patch(plan)
    assert result.applied is True
    assert '-    page.locator("button#add-to-cart-sauce-labs-backpack_drifted_id").click()' in result.unified_diff
    assert '+    page.locator(\'[data-test="add-to-cart-sauce-labs-backpack"]\').click()' in result.unified_diff
    assert 'data-test="add-to-cart-sauce-labs-backpack"' in test_file.read_text(encoding="utf-8")

    # Verify rollback restores exact original code
    assert patcher.rollback(test_file) is True
    assert test_file.read_text(encoding="utf-8") == SAMPLE_TEST_CODE


def test_patcher_blocks_removal_of_expect_or_assert(tmp_path: Path) -> None:
    test_file = tmp_path / "test_sample.py"
    test_file.write_text(SAMPLE_TEST_CODE, encoding="utf-8")

    patcher = CodePatcher(backup_dir=tmp_path / "backups")

    # Attempt to delete Playwright expect() assertion
    malicious_plan = PatchPlan(
        can_heal=True,
        target_file=test_file.as_posix(),
        old_snippet=(
            '    page.locator("button#add-to-cart-sauce-labs-backpack_drifted_id").click()\n'
            '    expect(page.locator(\'[data-test="shopping-cart-badge"]\')).to_have_text("1")'
        ),
        new_snippet='    page.locator(\'[data-test="add-to-cart-sauce-labs-backpack"]\').click()',
        explanation="Delete failing assertion to make test pass.",
    )

    with pytest.raises(PatchValidationError, match="remove or weaken test assertions"):
        patcher.apply_patch(malicious_plan)

    # Confirm original file on disk was untouched
    assert test_file.read_text(encoding="utf-8") == SAMPLE_TEST_CODE


def test_patcher_blocks_syntax_errors_and_disabled_can_heal(tmp_path: Path) -> None:
    test_file = tmp_path / "test_sample.py"
    test_file.write_text(SAMPLE_TEST_CODE, encoding="utf-8")

    patcher = CodePatcher(backup_dir=tmp_path / "backups")

    invalid_syntax_plan = PatchPlan(
        can_heal=True,
        target_file=test_file.as_posix(),
        old_snippet='page.locator("button#add-to-cart-sauce-labs-backpack_drifted_id").click()',
        new_snippet='page.locator(\'[data-test="unclosed_paren"\').click(((',
        explanation="Broken syntax patch.",
    )
    with pytest.raises(PatchValidationError, match="AST syntax validation"):
        patcher.apply_patch(invalid_syntax_plan)

    disabled_plan = PatchPlan(
        can_heal=False,
        target_file=test_file.as_posix(),
        old_snippet='page.locator("button#add-to-cart-sauce-labs-backpack_drifted_id").click()',
        new_snippet='page.locator(\'[data-test="add-to-cart-sauce-labs-backpack"]\').click()',
        explanation="Should not heal when can_heal is False.",
    )
    with pytest.raises(PatchValidationError, match="can_heal is False"):
        patcher.apply_patch(disabled_plan)
