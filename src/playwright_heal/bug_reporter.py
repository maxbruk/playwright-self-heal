"""Automated defect documentation and GitHub Issue generator for application bugs."""

from __future__ import annotations

import json
import logging
import os
import re
from datetime import UTC, datetime
from pathlib import Path

import httpx

from playwright_heal.models import BugReport, FailureAnalysis, FailureManifest, NetworkEvent

logger = logging.getLogger(__name__)


class BugReportGenerator:
    """Generates reproduction-ready Markdown bug reports and optional GitHub Issues."""

    def __init__(
        self,
        output_dir: Path | str = Path(".heal_artifacts/bug_reports"),
    ) -> None:
        self.output_dir = Path(output_dir)

    @staticmethod
    def build_curl_command(event: NetworkEvent) -> str:
        """Construct a reproducible cURL command from a captured NetworkEvent."""
        method = event.method.upper()
        parts: list[str] = [f"curl -i -X {method} '{event.url}'"]
        for header_key, header_val in sorted(event.request_headers.items()):
            lower_key = header_key.lower()
            if lower_key in {"accept", "content-type", "authorization", "user-agent"}:
                safe_val = header_val.replace("'", "\\'")
                parts.append(f"  -H '{header_key}: {safe_val}'")
        if event.request_post_data:
            escaped_body = event.request_post_data.replace("'", "\\'")
            parts.append(f"  --data-raw '{escaped_body}'")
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
            primary_evt = error_events[0]
            curl_cmd = self.build_curl_command(primary_evt)
            body_preview = primary_evt.response_body.strip() or '{"status": 500}'
            try:
                parsed_json = json.loads(body_preview)
                body_preview = json.dumps(parsed_json, indent=2)
            except Exception:
                pass

            network_section = f"""
## HTTP Network Interception & Reproduction (`cURL`)

- **Request URL**: `{primary_evt.method} {primary_evt.url}`
- **HTTP Status**: `{primary_evt.status} {primary_evt.status_text or "Internal Server Error"}`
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
    ) -> tuple[Path, str | None]:
        """Write Markdown bug report to disk and optionally create a GitHub Issue."""
        self.output_dir.mkdir(parents=True, exist_ok=True)
        safe_test = re.sub(r"[^a-zA-Z0-9_.-]", "_", manifest.test_name)
        ts_slug = datetime.now(UTC).strftime("%Y%m%d_%H%M%S")
        report_path = self.output_dir / f"BUG_{safe_test}_{ts_slug}.md"

        markdown_body = self.render_markdown(report, analysis, manifest)
        report_path.write_text(markdown_body, encoding="utf-8")

        github_issue_url = self.create_github_issue_if_configured(
            title=f"[{report.severity}] {report.title}",
            body=markdown_body,
        )
        return report_path, github_issue_url

    @staticmethod
    def create_github_issue_if_configured(title: str, body: str) -> str | None:
        """Create a GitHub Issue via REST API when GITHUB_TOKEN and GITHUB_REPOSITORY are set."""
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
        payload = {
            "title": title,
            "body": body,
            "labels": ["bug", "automated-rca"],
        }

        try:
            with httpx.Client(timeout=10.0) as client:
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
        except Exception as exc:
            logger.warning("Failed to publish GitHub Issue: %s", exc)

        return None
