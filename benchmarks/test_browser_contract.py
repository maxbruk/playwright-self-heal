"""Exercise the full plugin, patcher and subprocess loop with local Chromium pages."""

from pathlib import Path

import pytest

from playwright_heal.runner import SelfHealingRunner

CONTROL = """
def test_control(page):
    page.set_content("<button>Checkout</button>")
    assert page.get_by_role("button").inner_text() == "Checkout"
"""

DRIFT = """
def test_drift(page):
    page.set_default_timeout(1200)
    page.set_content('<button data-test="submit-order" onclick="this.textContent=123">Submit</button>')
    page.locator("#old-submit").click()
    assert page.get_by_role("button").inner_text() == "123"
"""

DEFECT = """
def test_outage(page):
    page.route("https://shop.test/**", lambda route: route.fulfill(status=503, body="Unavailable"))
    response = page.goto("https://shop.test/orders")
    assert response.status == 200
"""

LATE_DEFECT = """
def test_late_outage(page):
    page.set_default_timeout(1200)
    page.set_content('<button data-test="confirm-order">Confirm</button>')
    page.locator("#old-confirm").click()
    page.route("https://shop.test/**", lambda route: route.fulfill(status=500, body="Error"))
    response = page.goto("https://shop.test/orders")
    assert response.status == 200
"""


def test_four_browser_outcomes(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(tmp_path)
    suite = Path("sample")
    suite.mkdir()
    source = CONTROL + DRIFT + DEFECT + LATE_DEFECT
    case = suite / "test_orders.py"
    case.write_text(source, encoding="utf-8")
    runner = SelfHealingRunner(suite, model_name="heuristic")
    summary = runner.run_suite()
    assert not summary.collection_error
    assert summary.total_tests == 4, [o.nodeid for o in summary.outcomes]
    assert summary.inference_mode == "heuristic"
    assert {
        outcome.test_name.split("[")[0]: (outcome.final_status, outcome.attempts_used)
        for outcome in summary.outcomes
    } == {
        "test_control": ("PASSED", 0),
        "test_drift": ("HEALED", 1),
        "test_outage": ("APP_BUG", 0),
        "test_late_outage": ("APP_BUG", 1),
    }
    for outcome in summary.outcomes:
        if outcome.final_status == "APP_BUG":
            assert outcome.bug_report_path
            assert Path(outcome.bug_report_path).is_file()
    after = case.read_text(encoding="utf-8")
    assert "#old-submit" not in after
    assert LATE_DEFECT in after
    assert DEFECT in after
    runner.patcher.restore_all_backups(suite)
    assert case.read_text(encoding="utf-8") == source
