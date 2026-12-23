"""Smoke-test the actual downloadable artifact on a disconnected browser."""

from pathlib import Path

from playwright.sync_api import Browser

from .render import TITLE, read_bundle
from .score import IDS, report
from .tasks import TASKS


def test_offline_scorecard_and_every_frame(browser: Browser, tmp_path: Path) -> None:
    file = tmp_path / TITLE
    file.write_bytes(read_bundle())
    scores = report()
    page = browser.new_page(offline=True, viewport={"width": 1360, "height": 950})
    errors = []
    page.on("pageerror", lambda error: errors.append(str(error)))
    page.goto(file.as_uri())
    assert page.locator(".cell").count() == len(IDS) * 48
    page.locator('[data-key="B14"]').first.click()
    assert page.locator("#case").input_value() == "B14"
    page.locator('[data-tab="desktop"]').click()
    page.locator("#task").wait_for()
    for model in IDS:
        page.locator(f'[data-model="{model}"]').click()
        for key in TASKS:
            page.locator("#task").select_option(key)
            steps = page.locator(".step")
            assert steps.count() == len(scores["desktop"][model]["episodes"][key]["trace"]) + 1
            for i in range(steps.count()):
                steps.nth(i).evaluate("button => button.click()")
                page.locator("#frame").evaluate("img => img.decode()")
                assert page.locator("#frame").evaluate(
                    "img => img.naturalWidth === 800 && img.naturalHeight === 500"
                )
            assert page.locator("#position").text_content() == "Final state"
    page.set_viewport_size({"width": 390, "height": 844})
    for tab in ("method", "desktop", "browser"):
        page.locator(f'[data-tab="{tab}"]').click()
        page.locator(f'nav .active[data-tab="{tab}"]').wait_for()
        assert page.evaluate("document.documentElement.scrollWidth") <= 390
    page.locator(".mobile-kind").select_option("missing")
    assert page.locator(".cell:visible").count() == 32
    assert not errors
    page.close()
