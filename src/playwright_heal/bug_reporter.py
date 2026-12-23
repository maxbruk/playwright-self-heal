"""Automated defect documentation and GitHub Issue generator for application bugs."""

from __future__ import annotations

import json
import logging
import os
import re
import shlex
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx

from playwright_heal.models import BugReport, FailureAnalysis, FailureManifest, NetworkEvent

logger = logging.getLogger(__name__)

SENSITIVE_HEADERS: frozenset[str] = frozenset(
    {
        "authorization",
        "proxy-authorization",
        "cookie",
        "set-cookie",
        "x-api-key",
        "x-auth-token",
    }
)
ALLOWED_CURL_HEADERS: frozenset[str] = frozenset({"accept", "content-type", "user-agent"})
SENSITIVE_PAYLOAD_KEYS: frozenset[str] = frozenset(
    {
        "password",
        "passwd",
        "secret",
        "token",
        "api_key",
        "apikey",
        "authorization",
    }
)
FORM_SECRET_RE = re.compile(
    r"(?i)\b(password|passwd|secret|token|api_key|apikey|authorization)=([^&\s]+)"
)


def _redact_json_value(obj: Any) -> Any:
    """Recursively mask sensitive fields inside parsed JSON payloads."""
    if isinstance(obj, dict):
        redacted: dict[str, Any] = {}
        for key, val in obj.items():
            key_lower = str(key).lower()
            if key_lower in SENSITIVE_PAYLOAD_KEYS or any(
                sensitive in key_lower for sensitive in ("password", "secret", "token", "api_key")
            ):
                redacted[str(key)] = "<REDACTED>"
            else:
                redacted[str(key)] = _redact_json_value(val)
        return redacted
    if isinstance(obj, list):
        return [_redact_json_value(item) for item in obj]
    return obj


def _redact_sensitive_payload(payload: str) -> str:
    """Redact credentials/tokens from JSON or form-encoded HTTP request payloads."""
    try:
        parsed = json.loads(payload)
        if isinstance(parsed, (dict, list)):
            return json.dumps(_redact_json_value(parsed))
    except json.JSONDecodeError:
        pass
    return FORM_SECRET_RE.sub(r"\1=<REDACTED>", payload)


def redact_network_event(event: NetworkEvent) -> NetworkEvent:
    """Keep approved headers and scrub structured payloads before storage or inference."""
    headers = {
        key: "<REDACTED>" if key.lower() in SENSITIVE_HEADERS else value
        for key, value in event.request_headers.items()
        if key.lower() in SENSITIVE_HEADERS | ALLOWED_CURL_HEADERS
    }
    return event.model_copy(
        update={
            "url": FORM_SECRET_RE.sub(r"\1=<REDACTED>", event.url),
            "request_headers": headers,
            "request_post_data": (
                _redact_sensitive_payload(event.request_post_data)
                if event.request_post_data
                else None
            ),
            "response_body": _redact_sensitive_payload(event.response_body),
        }
    )


class BugReportGenerator:
    """Generates reproduction-ready Markdown bug reports and optional GitHub Issues."""

    def __init__(
        self,
        output_dir: Path | str = Path(".heal_artifacts/bug_reports"),
    ) -> None:
        self.output_dir = Path(output_dir)

    @staticmethod
    def build_curl_command(event: NetworkEvent) -> str:
        """Construct a sanitized, shell-escaped cURL command from a captured NetworkEvent."""
        event = redact_network_event(event)
        method = event.method.upper()
        parts: list[str] = [f"curl -i -X {shlex.quote(method)} {shlex.quote(event.url)}"]
        for header_key, header_val in sorted(event.request_headers.items()):
            lower_key = header_key.lower()
            if lower_key in SENSITIVE_HEADERS:
                header_str = f"{header_key}: <REDACTED>"
                parts.append(f"  -H {shlex.quote(header_str)}")
            elif lower_key in ALLOWED_CURL_HEADERS:
                header_str = f"{header_key}: {header_val}"
                parts.append(f"  -H {shlex.quote(header_str)}")
        if event.request_post_data:
            redacted_body = _redact_sensitive_payload(event.request_post_data)
            parts.append(f"  --data-raw {shlex.quote(redacted_body)}")
        return " \\\n".join(parts)

    def render_markdown(
        self,
        report: BugReport,
        analysis: FailureAnalysis,
        manifest: FailureManifest,
    ) -> str:
        """Transform BugReport, FailureAnalysis, and FailureManifest into Markdown."""
        timestamp = datetime.now(UTC).strftime("%Y-%m-%d %H:%M:%S UTC")
        server_errors = [evt for evt in manifest.network_logs if evt.status >= 500]
        error_events = server_errors or [evt for evt in manifest.network_logs if evt.status >= 400]

        steps_md = "\n".join(
            f"{idx}. {step}" for idx, step in enumerate(report.steps_to_reproduce, start=1)
        )

        network_section = ""
        if error_events:
            primary_evt = redact_network_event(error_events[0])
            curl_cmd = self.build_curl_command(primary_evt)
            body_preview = primary_evt.response_body.strip() or "<empty response body>"
            try:
                parsed_json = json.loads(body_preview)
                body_preview = json.dumps(parsed_json, indent=2)
            except json.JSONDecodeError:
                pass

            network_section = f"""
## HTTP Network Interception & Reproduction (`cURL`)

- **Request URL**: `{primary_evt.method} {primary_evt.url}`
- **HTTP Status**: `{primary_evt.status} {primary_evt.status_text or "Error"}`
- **Resource Type**: `{primary_evt.resource_type}`

### Reproducible `cURL` Command
```bash
{curl_cmd}
```

### Server Response Payload
```json
{body_preview}
```
"""

        return f"""# 🚨 Automated Root Cause Defect Report: {report.title}

| Field | Value |
| :--- | :--- |
| **Severity** | `{report.severity}` |
| **Failure Category** | `{analysis.category.value}` |
| **Confidence Score** | `{analysis.confidence_score:.0%}` |
| **Affected Endpoint / Screen** | `{report.affected_endpoint_or_screen}` |
| **Failing Test Node** | `{manifest.nodeid}` |
| **Self-Healing Action** | `BYPASSED (Safety Gate: is_app_bug=True — Test Integrity Preserved)` |
| **Generated At** | `{timestamp}` |

---

## Executive Summary
{analysis.summary}

## Root Cause Diagnosis
{analysis.root_cause}

---

## Steps to Reproduce
{steps_md}

## Expected vs. Actual Behavior
- **Expected Result**: {report.expected_result}
- **Actual Result**: {report.actual_result}
{network_section}
---

## Technical Diagnostics & Stack Trace
{report.technical_diagnostics}

```text
{manifest.traceback.strip()}
```

## Pruned DOM Snapshot at Failure (`{manifest.token_stats.token_savings_pct:.1f}%` Token Reduction)
```html
{manifest.pruned_dom}
```
"""

    def write_report(
        self,
        report: BugReport,
        analysis: FailureAnalysis,
        manifest: FailureManifest,
        *,
        create_github_issue: bool = False,
    ) -> tuple[Path, str | None]:
        """Write Markdown bug report to disk and optionally create a deduplicated GitHub Issue."""
        self.output_dir.mkdir(parents=True, exist_ok=True)
        safe_test = re.sub(r"[^a-zA-Z0-9_.-]", "_", manifest.test_name)
        ts_slug = datetime.now(UTC).strftime("%Y%m%d_%H%M%S")
        report_path = self.output_dir / f"BUG_{safe_test}_{ts_slug}.md"

        markdown_body = self.render_markdown(report, analysis, manifest)
        report_path.write_text(markdown_body, encoding="utf-8")

        github_issue_url: str | None = None
        if create_github_issue:
            github_issue_url = self.create_github_issue_if_configured(
                title=f"[{report.severity}] {report.title}",
                body=markdown_body,
                dedup_key=manifest.nodeid,
            )
        return report_path, github_issue_url

    @staticmethod
    def create_github_issue_if_configured(
        title: str,
        body: str,
        dedup_key: str | None = None,
    ) -> str | None:
        """Create a GitHub Issue via REST API when configured, deduplicating open RCA issues."""
        token = os.environ.get("GITHUB_TOKEN", "").strip()
        repo = os.environ.get("GITHUB_REPOSITORY", "").strip()
        if not token or not repo or "/" not in repo:
            return None

        api_url = f"https://api.github.com/repos/{repo}/issues"
        headers = {
            "Authorization": f"Bearer {token}",
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
        }

        try:
            with httpx.Client(timeout=10.0) as client:
                if dedup_key:
                    existing_resp = client.get(
                        api_url,
                        headers=headers,
                        params={
                            "state": "open",
                            "labels": "automated-rca",
                            "per_page": 50,
                        },
                    )
                    if existing_resp.status_code == 200:
                        for issue in existing_resp.json():
                            issue_body = str(issue.get("body") or "")
                            issue_title = str(issue.get("title") or "")
                            if dedup_key in issue_body or dedup_key in issue_title:
                                existing_url = issue.get("html_url")
                                if isinstance(existing_url, str):
                                    logger.info(
                                        "Reusing existing open automated-rca GitHub Issue: %s",
                                        existing_url,
                                    )
                                    return existing_url

                payload = {
                    "title": title,
                    "body": body,
                    "labels": ["bug", "automated-rca"],
                }
                response = client.post(api_url, headers=headers, json=payload)
                if response.status_code in (200, 201):
                    data = response.json()
                    html_url = data.get("html_url")
                    if isinstance(html_url, str):
                        return html_url
                else:
                    logger.warning(
                        "GitHub Issue creation returned HTTP %s: %s",
                        response.status_code,
                        response.text[:200],
                    )
        except httpx.HTTPError as exc:
            logger.warning("HTTP error while communicating with GitHub Issues API: %s", exc)
        except Exception as exc:
            logger.warning("Failed to publish GitHub Issue: %s", exc)

        return None
