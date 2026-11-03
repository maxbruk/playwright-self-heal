"""Broken test: Obsolete/drifted Add-to-Cart button selector on SauceDemo inventory page."""

from __future__ import annotations

from playwright.sync_api import Page, expect


def test_inventory_add_to_cart(page: Page) -> None:
    """Attempt to add Sauce Labs Backpack to cart using a drifted button ID selector."""
    page.goto("https://www.saucedemo.com/")
    page.locator('[data-test="username"]').fill("standard_user")
    page.locator('[data-test="password"]').fill("secret_sauce")
    page.locator('[data-test="login-button"]').click()

    # Intentional selector drift: legacy ID suffix '_drifted_id' no longer matches DOM
    page.locator("button#add-to-cart-sauce-labs-backpack_drifted_id").click()

    expect(page.locator('[data-test="shopping-cart-badge"]')).to_have_text("1")
