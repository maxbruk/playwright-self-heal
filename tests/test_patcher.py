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
        new_snippet="page.locator('[data-test=\"add-to-cart-sauce-labs-backpack\"]').click()",
        explanation="Use resilient data-test attribute.",
    )

    result = patcher.apply_patch(plan)
    assert result.applied is True
    assert (
        '-    page.locator("button#add-to-cart-sauce-labs-backpack_drifted_id").click()'
        in result.unified_diff
    )
    assert (
        "+    page.locator('[data-test=\"add-to-cart-sauce-labs-backpack\"]').click()"
        in result.unified_diff
    )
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
        new_snippet="    page.locator('[data-test=\"add-to-cart-sauce-labs-backpack\"]').click()",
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
        new_snippet="page.locator('[data-test=\"unclosed_paren\"').click(((",
        explanation="Broken syntax patch.",
    )
    with pytest.raises(PatchValidationError, match="AST syntax validation"):
        patcher.apply_patch(invalid_syntax_plan)

    disabled_plan = PatchPlan(
        can_heal=False,
        target_file=test_file.as_posix(),
        old_snippet='page.locator("button#add-to-cart-sauce-labs-backpack_drifted_id").click()',
        new_snippet="page.locator('[data-test=\"add-to-cart-sauce-labs-backpack\"]').click()",
        explanation="Should not heal when can_heal is False.",
    )
    with pytest.raises(PatchValidationError, match="can_heal is False"):
        patcher.apply_patch(disabled_plan)


def test_patcher_blocks_tautological_assert_and_weakened_expect(tmp_path: Path) -> None:
    sample_with_status = """from playwright.sync_api import Page, expect


def test_contract(page: Page) -> None:
    status = 200
    assert status == 200
    expect(page.locator("#old-badge")).to_have_text("1")
"""
    test_file = tmp_path / "test_contract.py"
    test_file.write_text(sample_with_status, encoding="utf-8")
    patcher = CodePatcher(backup_dir=tmp_path / "backups")

    tautology_plan = PatchPlan(
        can_heal=True,
        target_file=test_file.as_posix(),
        old_snippet="assert status == 200",
        new_snippet="assert True",
        explanation="Replace assertion with tautology.",
    )
    with pytest.raises(PatchValidationError, match="tautological assert"):
        patcher.apply_patch(tautology_plan)

    changed_matcher_plan = PatchPlan(
        can_heal=True,
        target_file=test_file.as_posix(),
        old_snippet='expect(page.locator("#old-badge")).to_have_text("1")',
        new_snippet='expect(page.locator("body")).to_be_visible()',
        explanation="Weaken matcher to body visibility.",
    )
    with pytest.raises(PatchValidationError, match="remove or weaken test assertions"):
        patcher.apply_patch(changed_matcher_plan)

    changed_expected_arg_plan = PatchPlan(
        can_heal=True,
        target_file=test_file.as_posix(),
        old_snippet='expect(page.locator("#old-badge")).to_have_text("1")',
        new_snippet='expect(page.locator("#old-badge")).to_have_text("2")',
        explanation="Change expected assertion text.",
    )
    with pytest.raises(PatchValidationError, match="remove or weaken test assertions"):
        patcher.apply_patch(changed_expected_arg_plan)

    catchall_target_plan = PatchPlan(
        can_heal=True,
        target_file=test_file.as_posix(),
        old_snippet='expect(page.locator("#old-badge")).to_have_text("1")',
        new_snippet='expect(page.locator("body")).to_have_text("1")',
        explanation="Replace locator inside expect with catch-all body.",
    )
    with pytest.raises(PatchValidationError, match="catch-all selector"):
        patcher.apply_patch(catchall_target_plan)

    assert test_file.read_text(encoding="utf-8") == sample_with_status


def test_patcher_allows_healing_locator_inside_expect_with_same_matcher(tmp_path: Path) -> None:
    sample = """from playwright.sync_api import Page, expect


def test_expect_locator_heal(page: Page) -> None:
    expect(page.locator("#old-badge")).to_have_text("1")
"""
    test_file = tmp_path / "test_expect_heal.py"
    test_file.write_text(sample, encoding="utf-8")
    patcher = CodePatcher(backup_dir=tmp_path / "backups")

    valid_plan = PatchPlan(
        can_heal=True,
        target_file=test_file.as_posix(),
        old_snippet='expect(page.locator("#old-badge")).to_have_text("1")',
        new_snippet='expect(page.locator(\'[data-test="badge"]\')).to_have_text("1")',
        explanation="Heal drifted locator while keeping expect matcher and text intact.",
    )
    result = patcher.apply_patch(valid_plan)
    assert result.applied is True
    assert '[data-test="badge"]' in test_file.read_text(encoding="utf-8")


def test_patcher_nested_dir_backups_do_not_collide(tmp_path: Path) -> None:
    dir_a = tmp_path / "suite_a"
    dir_b = tmp_path / "suite_b"
    dir_a.mkdir()
    dir_b.mkdir()
    code_a = 'def test_a(page):\n    page.locator("#old_a").click()\n    assert True is not False\n'
    code_b = 'def test_b(page):\n    page.locator("#old_b").click()\n    assert True is not False\n'
    file_a = dir_a / "test_same.py"
    file_b = dir_b / "test_same.py"
    file_a.write_text(code_a, encoding="utf-8")
    file_b.write_text(code_b, encoding="utf-8")

    patcher = CodePatcher(backup_dir=tmp_path / "backups")
    patcher.apply_patch(
        PatchPlan(
            can_heal=True,
            target_file=file_a.as_posix(),
            old_snippet='page.locator("#old_a").click()',
            new_snippet='page.locator("#new_a").click()',
            explanation="Heal suite_a",
        )
    )
    patcher.apply_patch(
        PatchPlan(
            can_heal=True,
            target_file=file_b.as_posix(),
            old_snippet='page.locator("#old_b").click()',
            new_snippet='page.locator("#new_b").click()',
            explanation="Heal suite_b",
        )
    )

    restored = patcher.restore_all_backups(target_dir=tmp_path)
    assert len(restored) == 2
    assert file_a.read_text(encoding="utf-8") == code_a
    assert file_b.read_text(encoding="utf-8") == code_b


@pytest.mark.parametrize(
    "new_line",
    [
        "return",
        "page.reload()",
        'page.locator("#new").click()\n    return',
        "page.locator(get_selector()).click()",
        'page.locator("#new").click(force=True)',
    ],
)
def test_rejects_edits_outside_literal_lookups(new_line: str) -> None:
    original = 'def test_x(page):\n    page.locator("#old").click()\n    assert page.url'
    with pytest.raises(PatchValidationError, match="literal locator"):
        CodePatcher.validate_code_safety(
            original, original.replace('page.locator("#old").click()', new_line)
        )


def test_rollback_preserves_an_earlier_verified_edit(tmp_path: Path) -> None:
    path = tmp_path / "test_x.py"
    source = 'def test_x(page):\n    page.locator("#old").click()\n    assert page.url\n'
    path.write_text(source, encoding="utf-8")
    patcher = CodePatcher(tmp_path / "backups")
    plan = PatchPlan(
        can_heal=True,
        target_file=str(path),
        old_snippet="#old",
        new_snippet="#one",
        explanation="Try the first candidate",
    )
    patcher.apply_patch(plan)
    patcher.accept(path)
    patcher.apply_patch(plan.model_copy(update={"old_snippet": "#one", "new_snippet": "#two"}))
    assert patcher.rollback(path)
    assert path.read_text(encoding="utf-8") == source.replace("#old", "#one")
    patcher.restore_all_backups(tmp_path)
    assert path.read_text(encoding="utf-8") == source
