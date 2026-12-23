"""Playwright actions shared by capture and the Linux guest."""

import re
from contextlib import contextmanager

from playwright.sync_api import Browser, Page, Route

from .scenarios import Scenario

BUTTON = re.compile(r"#[a-z][a-z0-9-]*")


@contextmanager
def screen(chromium: Browser, case: Scenario, *, clean: bool = False):
    state = case.state(clean)
    context = chromium.new_context(service_workers="block")
    try:
        page = context.new_page()
        page.set_default_timeout(2500)
        service = case.url.removesuffix("/dashboard") + "/api/" + case.flow.route
        noise = "https://metrics.test/beacon"
        events = []

        def intercept(route: Route) -> None:
            url = route.request.url
            if url == case.url:
                route.fulfill(
                    content_type="text/html", body="<!doctype html><body><main></main></body>"
                )
            elif url == service:
                route.fulfill(status=state["status"], json={"html": state["markup"]})
            elif url == noise:
                route.fulfill(status=503, headers={"access-control-allow-origin": "*"}, body="")
            else:
                route.abort()

        page.route("**/*", intercept)
        page.on(
            "response",
            lambda response: events.append({"url": response.url, "status": response.status}),
        )
        page.goto(case.url)
        page.evaluate(
            """async ([service, noise, effects]) => {
                if (noise) await fetch(noise);
                const payload = await (await fetch(service)).json();
                document.querySelector('main').innerHTML = payload.html;
                document.querySelectorAll('button').forEach(button => {
                    button.onclick = () => document.querySelector('output').textContent = effects[button.id];
                });
            }""",
            [service, noise if state["noise"] else None, state["effects"]],
        )
        if events[-1] != {"url": service, "status": state["status"]}:
            raise RuntimeError("Unexpected service response")
        yield page, events
    finally:
        context.close()


def click(page: Page, selector: str) -> str:
    if not BUTTON.fullmatch(selector):
        return "invalid selector"
    button = page.locator("button" + selector)
    if button.count() != 1 or not button.is_visible() or not button.is_enabled():
        return "not actionable"
    button.click()
    return page.locator("#result").inner_text()
