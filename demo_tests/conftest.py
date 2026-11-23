"""Demo suite fixture configuration (failure capture is handled by playwright_heal.pytest_plugin)."""

from __future__ import annotations

import pytest


@pytest.fixture(autouse=True)
def _configure_demo_timeouts(request: pytest.FixtureRequest) -> None:
    """Keep SauceDemo demo timeout windows tight so locator drift fails rapidly."""
    if "page" in request.fixturenames:
        page = request.getfixturevalue("page")
        page.set_default_navigation_timeout(20000)
        page.set_default_timeout(3500)
