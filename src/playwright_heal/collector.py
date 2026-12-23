"""Failure context extractor and artifact persistence engine."""

from __future__ import annotations

import hashlib
import inspect
import logging
import re
from pathlib import Path
from typing import Any

from pydantic import ValidationError

from playwright_heal.bug_reporter import redact_network_event
from playwright_heal.models import FailureManifest, NetworkEvent, TokenReductionStats
from playwright_heal.pruner import DOMPruner

logger = logging.getLogger(__name__)

DEFAULT_ARTIFACT_ROOT = Path(".heal_artifacts")
LOCATOR_CALL_RE = re.compile(
    r"""page\.(?:locator|get_by_role|get_by_test_id|get_by_text|get_by_placeholder|get_by_label)\(\s*(['"`].*?['"`])\s*\)"""
)


def artifact_key_for_nodeid(nodeid: str) -> str:
    """Build a collision-free, filesystem-safe artifact directory name for a pytest nodeid."""
    normalized = nodeid.replace("::", "__").replace("/", "__").replace("\\", "__")
    slug = re.sub(r"[^a-zA-Z0-9_.-]", "_", normalized).strip("_.")
    digest = hashlib.sha256(nodeid.encode("utf-8")).hexdigest()[:8]
    if not slug:
        return f"test_{digest}"
    return f"{slug[:80]}_{digest}"


class FailureCollector:
    """Extracts and persists failure context (DOM, network logs, traceback, source) for RCA."""

    def __init__(self, artifact_root: Path | str = DEFAULT_ARTIFACT_ROOT) -> None:
        self.artifact_root = Path(artifact_root)
        self.pruner = DOMPruner()

    @staticmethod
    def capture_full_dom(page: Any) -> str:
        """Capture the genuine live HTML DOM from a Playwright Page via page.content()."""
        try:
            content = str(page.content())
            if content.strip():
                return content
        except Exception as exc:
            logger.debug("Unable to capture page.content() from Playwright Page: %s", exc)
        return "<html><body></body></html>"

    @staticmethod
    def extract_test_source(test_callable: Any, test_file: Path) -> tuple[str, int]:
        """Extract the full source code of the failing test file and starting line number."""
        line_number = 1
        try:
            _, line_number = inspect.getsourcelines(test_callable)
        except (OSError, TypeError) as exc:
            logger.debug("Could not resolve source line number: %s", exc)
            line_number = 1

        try:
            if test_file.exists():
                return test_file.read_text(encoding="utf-8"), line_number
        except OSError as exc:
            logger.debug("Could not read test file %s: %s", test_file, exc)

        try:
            return inspect.getsource(test_callable), line_number
        except (OSError, TypeError) as exc:
            logger.debug("Could not inspect callable source: %s", exc)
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
        artifact_key = artifact_key_for_nodeid(nodeid or test_name)
        test_artifact_dir = self.artifact_root / artifact_key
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
            network_logs=[redact_network_event(evt) for evt in network_logs or []],
            console_logs=console_logs or [],
        )

        manifest_path.write_text(
            manifest.model_dump_json(indent=2),
            encoding="utf-8",
        )
        return manifest

    def load_manifest(self, key: str) -> FailureManifest | None:
        """Load a persisted FailureManifest by full nodeid (preferred) or test_name fallback."""
        direct_path = self.artifact_root / artifact_key_for_nodeid(key) / "manifest.json"
        if direct_path.exists():
            try:
                return FailureManifest.model_validate_json(direct_path.read_text(encoding="utf-8"))
            except (OSError, ValidationError) as exc:
                logger.debug("Failed to load manifest %s: %s", direct_path, exc)

        manifests = self.list_manifests()
        for manifest in manifests:
            if manifest.nodeid == key:
                return manifest
        # pytest prints paths relative to its invocation directory, while item.nodeid
        # uses rootdir. Match the entire class/test/parameter suffix in either case.
        file_part, separator, suffix = key.partition("::")
        if separator:
            displayed = Path(file_part.replace("\\", "/")).resolve()
            for manifest in manifests:
                if (
                    manifest.nodeid.partition("::")[2] == suffix
                    and Path(manifest.test_file).resolve() == displayed
                ):
                    return manifest
            return None
        for manifest in manifests:
            if manifest.test_name == key:
                return manifest
        return None

    def list_manifests(self) -> list[FailureManifest]:
        """Load all FailureManifest objects found under the artifact root directory."""
        if not self.artifact_root.exists():
            return []
        manifests: list[FailureManifest] = []
        for manifest_file in sorted(self.artifact_root.glob("*/manifest.json")):
            try:
                raw_json = manifest_file.read_text(encoding="utf-8")
                manifests.append(FailureManifest.model_validate_json(raw_json))
            except (OSError, ValidationError) as exc:
                logger.debug("Skipping invalid manifest %s: %s", manifest_file, exc)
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
