"""Broken test: Dynamic CSS class / form input locator drift during SauceDemo checkout."""

from __future__ import annotations

import re

from playwright.sync_api import Page, expect


def test_checkout_drift(page: Page) -> None:
    """Navigate to Checkout Step One and fill shipping form with drifted CSS selectors."""
    page.goto("https://www.saucedemo.com/")
    page.locator('[data-test="username"]').fill("standard_user")
    page.locator('[data-test="password"]').fill("secret_sauce")
    page.locator('[data-test="login-button"]').click()

    page.locator('[data-test="add-to-cart-sauce-labs-backpack"]').click()
    page.locator('[data-test="shopping-cart-link"]').click()
    page.locator('[data-test="checkout"]').click()

    # Intentional locator drift on checkout step one shipping inputs
    page.locator("input.first_name_drifted_selector").fill("Ada")
    page.locator("input.last_name_drifted_selector").fill("Lovelace")
    page.locator("input.postal_code_drifted_selector").fill("90210")
    page.locator("input.continue_btn_drifted_selector").click()

    expect(page).to_have_url(re.compile(r".*/checkout-step-two\.html"))
