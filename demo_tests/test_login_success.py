"""Control test: Valid authentication against SauceDemo (always passes)."""

from __future__ import annotations

import re

from playwright.sync_api import Page, expect


def test_login_success(page: Page) -> None:
    """Authenticate with standard_user credentials and verify inventory screen loads."""
    page.goto("https://www.saucedemo.com/")
    page.locator('[data-test="username"]').fill("standard_user")
    page.locator('[data-test="password"]').fill("secret_sauce")
    page.locator('[data-test="login-button"]').click()

    expect(page).to_have_url(re.compile(r".*/inventory\.html"))
    expect(page.locator('[data-test="inventory-container"]')).to_be_visible()
