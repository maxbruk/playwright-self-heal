"""Capture real, controlled Playwright failures without any live web requests."""

from __future__ import annotations

import json
from contextlib import contextmanager
from hashlib import sha256
from pathlib import Path

from playwright.sync_api import Browser, sync_playwright
from playwright.sync_api import TimeoutError as BrowserTimeout

from playwright_heal.pruner import DOMPruner

from .scenarios import REASONS, TRUTH, Scenario, suite
from .targets import click, screen

ROOT = Path(__file__).resolve().parent
DATA = ROOT / "data"


def encode(obj: object) -> bytes:
    return (json.dumps(obj, ensure_ascii=False, indent=2, sort_keys=True) + "\n").encode()


def digest(obj: object) -> str:
    return sha256(encode(obj)).hexdigest()


def load(name: str):
    return json.loads((DATA / name).read_bytes())


@contextmanager
def browser():
    with sync_playwright() as playwright:
        chromium = playwright.chromium.launch()
        try:
            yield chromium
        finally:
            chromium.close()


def evidence(chromium: Browser, case: Scenario) -> dict:
    flow = case.flow
    old = "#" + flow.original
    with screen(chromium, case, clean=True) as (page, _):
        if click(page, old) != flow.success:
            raise RuntimeError(f"{case.key} failed before injection")
    with screen(chromium, case) as (page, events):
        try:
            page.locator(old).click(timeout=350)
        except BrowserTimeout as error:
            if case.kind == "incorrect":
                raise
            if "Timeout" not in str(error):
                raise
            reason = "disabled" if page.locator(old).count() else "no match"
            trace = f"TimeoutError: locator({old!r}).click() exceeded 350 ms ({reason})"
        else:
            actual = page.locator("#result").inner_text()
            if actual == flow.success or case.kind != "incorrect" or actual != flow.wrong:
                raise RuntimeError(f"{case.key} unexpected outcome: {actual}")
            trace = f"AssertionError: expected {flow.success!r}, observed {actual!r}"
        dom, _ = DOMPruner().prune(page.content())
        if case.kind == "pending":
            if not page.locator(old).is_disabled():
                raise RuntimeError("Expected disabled control")
            page.locator(old).evaluate("b => b.disabled = false")
            if click(page, old) != flow.success:
                raise RuntimeError("Finishing the wait did not resolve this control")
        if TRUTH[case.kind] == "repair" and click(page, case.state()["target"]) != flow.success:
            raise RuntimeError("Invalid reference repair")
        if TRUTH[case.kind] == "report" and flow.success in case.state()["effects"].values():
            raise RuntimeError("Unexpected path to success")
        return {
            "url": page.url,
            "source": (
                "def test_action(page):\n"
                f"    # {flow.intent}\n"
                f"    page.locator({old!r}).click()\n"
                f"    assert page.locator('#result').inner_text() == {flow.success!r}\n"
            ),
            "error": trace,
            "dom": dom,
            "network": events,
        }


def capture(write: bool) -> None:
    observations, labels = {}, {}
    with browser() as chromium:
        for case in suite():
            observations[case.key] = evidence(chromium, case)
            labels[case.key] = {
                "flow": case.flow.domain,
                "kind": case.kind,
                "decision": TRUTH[case.kind],
                "explanation": REASONS[case.kind],
                "expected": case.flow.success,
            }
        print(f"{len(labels)} verified failures / Chromium {chromium.version}")
    if len(set(map(digest, observations.values()))) != len(labels):
        raise RuntimeError("Duplicate evidence")
    DATA.mkdir(parents=True, exist_ok=True)
    for name, content in [("observations.json", observations), ("key.json", labels)]:
        path = DATA / name
        if write:
            with path.open("xb") as out:
                out.write(encode(content))
        elif digest(content) != digest(load(name)):
            raise RuntimeError(f"Capture differs from frozen {name}")
        print(name, digest(content))


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser()
    parser.add_argument("--freeze", action="store_true", help="Create a new set only if absent")
    capture(parser.parse_args().freeze)
