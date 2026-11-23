"""Reusable pytest plugin for Playwright failure interception and DOM/network telemetry."""

from __future__ import annotations

import logging
import os
from collections.abc import Generator
from pathlib import Path
from typing import Any

import pytest

from playwright_heal.collector import DEFAULT_ARTIFACT_ROOT, FailureCollector
from playwright_heal.models import NetworkEvent

logger = logging.getLogger(__name__)


@pytest.fixture(autouse=True)
def _attach_heal_telemetry(request: pytest.FixtureRequest) -> None:
    """Attach Playwright network and console listeners whenever a test uses the `page` fixture."""
    pending_responses: list[tuple[Any, NetworkEvent]] = []
    console_logs: list[str] = []
    request.node._heal_pending_responses = pending_responses  # type: ignore[attr-defined]
    request.node._heal_console_logs = console_logs  # type: ignore[attr-defined]

    if "page" in request.fixturenames:
        page = request.getfixturevalue("page")

        def _on_response(response: Any) -> None:
            try:
                status = int(response.status)
                if status >= 400:
                    req = response.request
                    try:
                        headers = dict(req.headers)
                    except Exception as exc:
                        logger.debug("Could not read request headers: %s", exc)
                        headers = {}
                    event = NetworkEvent(
                        url=str(response.url),
                        method=str(req.method),
                        status=status,
                        status_text=str(response.status_text or ""),
                        resource_type=str(req.resource_type),
                        request_headers=headers,
                        request_post_data=req.post_data,
                        response_body="",
                    )
                    pending_responses.append((response, event))
            except Exception as exc:
                logger.debug("Failed to record Playwright network event: %s", exc)

        def _on_console(msg: Any) -> None:
            try:
                if msg.type in {"error", "warning"}:
                    console_logs.append(f"[{msg.type.upper()}] {msg.text}")
            except Exception as exc:
                logger.debug("Failed to record Playwright console message: %s", exc)

        page.on("response", _on_response)
        page.on("console", _on_console)


@pytest.hookimpl(hookwrapper=True)
def pytest_runtest_makereport(
    item: pytest.Item,
    call: pytest.CallInfo[None],
) -> Generator[None, Any, None]:
    """Intercept test call failures and persist pruned DOM + network context to .heal_artifacts/."""
    outcome = yield
    report = outcome.get_result()

    if report.when != "call" or not report.failed:
        return

    funcargs: dict[str, Any] = getattr(item, "funcargs", {})
    page = funcargs.get("page")
    if page is None:
        return

    artifact_dir = Path(
        os.environ.get("PLAYWRIGHT_HEAL_ARTIFACT_DIR", DEFAULT_ARTIFACT_ROOT.as_posix())
    )
    collector = FailureCollector(artifact_root=artifact_dir)

    raw_dom = collector.capture_full_dom(page)
    test_file = Path(str(item.fspath))
    try:
        rel_test_file = test_file.relative_to(Path.cwd())
    except ValueError:
        rel_test_file = test_file

    test_callable = getattr(item, "obj", None)
    test_source, line_no = collector.extract_test_source(test_callable, test_file)

    pending_responses: list[tuple[Any, NetworkEvent]] = getattr(
        item, "_heal_pending_responses", []
    )
    network_logs: list[NetworkEvent] = []
    for raw_resp, event in pending_responses:
        body_text = ""
        try:
            body_text = str(raw_resp.text())[:2000]
        except Exception as exc:
            logger.debug(
                "Could not read response body for %s (HTTP %s): %s",
                event.url,
                event.status,
                exc,
            )
        network_logs.append(event.model_copy(update={"response_body": body_text}))

    console_logs: list[str] = getattr(item, "_heal_console_logs", [])

    try:
        current_url = str(page.url)
    except Exception as exc:
        logger.debug("Could not read current page URL: %s", exc)
        current_url = ""

    traceback_text = str(report.longreprtext)
    error_lines = [
        line.strip() for line in traceback_text.splitlines() if line.strip().startswith("E ")
    ]
    error_summary = error_lines[0] if error_lines else "Playwright test execution failed."

    collector.save_failure_artifact(
        test_name=getattr(item, "originalname", None) or item.name,
        nodeid=item.nodeid,
        test_file=rel_test_file,
        line_number=line_no,
        current_url=current_url,
        error_message=error_summary,
        traceback_text=traceback_text,
        test_source=test_source,
        raw_dom=raw_dom,
        network_logs=network_logs,
        console_logs=console_logs,
    )
