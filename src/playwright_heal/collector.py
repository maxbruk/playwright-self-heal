"""Failure context extractor and artifact persistence engine."""

from __future__ import annotations

import inspect
import re
from pathlib import Path
from typing import Any

from playwright_heal.models import FailureManifest, NetworkEvent, TokenReductionStats
from playwright_heal.pruner import DOMPruner

DEFAULT_ARTIFACT_ROOT = Path(".heal_artifacts")
LOCATOR_CALL_RE = re.compile(
    r"""page\.(?:locator|get_by_role|get_by_test_id|get_by_text|get_by_placeholder|get_by_label)\(\s*(['"`].*?['"`])\s*\)"""
)


class FailureCollector:
    """Extracts and persists failure context (DOM, network logs, traceback, source) for RCA."""

    def __init__(self, artifact_root: Path | str = DEFAULT_ARTIFACT_ROOT) -> None:
        self.artifact_root = Path(artifact_root)
        self.pruner = DOMPruner()

    @staticmethod
    def capture_full_dom(page: Any) -> str:
        """Capture full HTML DOM from a Playwright Page, inlining active stylesheet rules."""
        try:
            raw_html: str = page.evaluate(
                """() => {
                    try {
                        const clone = document.documentElement.cloneNode(true);
                        let cssDump = "";
                        for (const sheet of Array.from(document.styleSheets || [])) {
                            try {
                                for (const rule of Array.from(sheet.cssRules || [])) {
                                    cssDump += rule.cssText + "\\n";
                                }
                            } catch (_) {}
                        }
                        if (cssDump) {
                            const styleTag = document.createElement("style");
                            styleTag.setAttribute("data-captured-runtime-css", "true");
                            styleTag.textContent = cssDump;
                            const head = clone.querySelector("head") || clone;
                            head.appendChild(styleTag);
                        }
                        return "<!DOCTYPE html>\\n" + clone.outerHTML;
                    } catch (_) {
                        return document.documentElement.outerHTML;
                    }
                }"""
            )
            if raw_html and len(raw_html) > 50:
                return raw_html
        except Exception:
            pass

        try:
            return str(page.content())
        except Exception:
            return "<html><body></body></html>"

    @staticmethod
    def extract_test_source(test_callable: Any, test_file: Path) -> tuple[str, int]:
        """Extract the full source code of the failing test function or file."""
        line_number = 1
        try:
            _, line_number = inspect.getsourcelines(test_callable)
        except Exception:
            line_number = 1

        try:
            if test_file.exists():
                return test_file.read_text(encoding="utf-8"), line_number
        except Exception:
            pass

        try:
            return inspect.getsource(test_callable), line_number
        except Exception:
            return "", line_number

    def save_failure_artifact(
        self,
        *,
        test_name: str,
        nodeid: str,
        test_file: str | Path,
        line_number: int,
        current_url: str,
        error_message: str,
        traceback_text: str,
        test_source: str,
        raw_dom: str,
        network_logs: list[NetworkEvent] | None = None,
        console_logs: list[str] | None = None,
    ) -> FailureManifest:
        """Prune DOM and write raw_dom.html, pruned_dom.html, and manifest.json."""
        safe_name = re.sub(r"[^a-zA-Z0-9_.-]", "_", test_name)
        test_artifact_dir = self.artifact_root / safe_name
        test_artifact_dir.mkdir(parents=True, exist_ok=True)

        pruned_dom, token_stats = self.pruner.prune(raw_dom)

        raw_dom_path = test_artifact_dir / "raw_dom.html"
        pruned_dom_path = test_artifact_dir / "pruned_dom.html"
        manifest_path = test_artifact_dir / "manifest.json"

        raw_dom_path.write_text(raw_dom, encoding="utf-8")
        pruned_dom_path.write_text(pruned_dom, encoding="utf-8")

        manifest = FailureManifest(
            test_name=test_name,
            nodeid=nodeid,
            test_file=Path(test_file).as_posix(),
            line_number=line_number,
            current_url=current_url,
            error_message=error_message,
            traceback=traceback_text,
            test_source=test_source,
            raw_dom_path=raw_dom_path.as_posix(),
            pruned_dom_path=pruned_dom_path.as_posix(),
            pruned_dom=pruned_dom,
            token_stats=token_stats,
            network_logs=network_logs or [],
            console_logs=console_logs or [],
        )

        manifest_path.write_text(
            manifest.model_dump_json(indent=2),
            encoding="utf-8",
        )
        return manifest

    def load_manifest(self, test_name: str) -> FailureManifest | None:
        """Load a persisted FailureManifest for the given test name."""
        safe_name = re.sub(r"[^a-zA-Z0-9_.-]", "_", test_name)
        manifest_path = self.artifact_root / safe_name / "manifest.json"
        if not manifest_path.exists():
            return None
        raw_json = manifest_path.read_text(encoding="utf-8")
        return FailureManifest.model_validate_json(raw_json)

    def list_manifests(self) -> list[FailureManifest]:
        """Load all FailureManifest objects found under the artifact root directory."""
        if not self.artifact_root.exists():
            return []
        manifests: list[FailureManifest] = []
        for manifest_file in sorted(self.artifact_root.glob("*/manifest.json")):
            try:
                raw_json = manifest_file.read_text(encoding="utf-8")
                manifests.append(FailureManifest.model_validate_json(raw_json))
            except Exception:
                continue
        return manifests

    @staticmethod
    def extract_failed_locators_from_source(
        test_source: str,
        traceback_text: str,
    ) -> list[str]:
        """Extract locator expressions referenced in the traceback or test source."""
        candidates: list[str] = []
        for match in LOCATOR_CALL_RE.finditer(traceback_text):
            expr = match.group(0)
            if expr not in candidates:
                candidates.append(expr)
        for match in LOCATOR_CALL_RE.finditer(test_source):
            expr = match.group(0)
            if expr not in candidates:
                candidates.append(expr)
        return candidates


def create_empty_token_stats() -> TokenReductionStats:
    """Create a zeroed TokenReductionStats instance."""
    return TokenReductionStats(raw_chars=0, pruned_chars=0, token_savings_pct=0.0)
