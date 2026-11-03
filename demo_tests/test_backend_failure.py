"""Broken test: Simulated HTTP 500 Internal Server Error during checkout via page.route()."""

from __future__ import annotations

from playwright.sync_api import Page, expect


def test_backend_failure(page: Page) -> None:
    """Simulate a 500 Internal Server Error on checkout-step-one.html that must NOT be healed."""
    page.goto("https://www.saucedemo.com/")
    page.locator('[data-test="username"]').fill("standard_user")
    page.locator('[data-test="password"]').fill("secret_sauce")
    page.locator('[data-test="login-button"]').click()

    page.locator('[data-test="add-to-cart-sauce-labs-backpack"]').click()
    page.locator('[data-test="shopping-cart-link"]').click()

    # Simulate backend 500 crash on checkout endpoint
    page.route(
        "**/checkout-step-one.html*",
        lambda route: route.fulfill(
            status=500,
            content_type="application/json",
            body='{"error": "Internal Server Error", "code": 500}',
        ),
    )

    # Trigger checkout endpoint validation and assert step-one form loads
    status_code = page.evaluate(
        "async () => { const res = await fetch('/checkout-step-one.html'); return res.status; }"
    )
    assert status_code == 200, f"Checkout endpoint crashed with HTTP {status_code}"
    expect(page.locator('[data-test="firstName"]')).to_be_visible()
