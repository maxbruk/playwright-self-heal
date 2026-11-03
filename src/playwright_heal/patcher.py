"""AST-validated code patch generator, assertion guard, and unified diff applicator."""

from __future__ import annotations

import ast
import difflib
from dataclasses import dataclass
from pathlib import Path

from playwright_heal.models import PatchPlan


class PatchValidationError(ValueError):
    """Raised when a proposed PatchPlan violates safety, syntax, or assertion guards."""


@dataclass(frozen=True)
class PatchResult:
    """Result of applying a PatchPlan to a target test file."""

    applied: bool
    target_file: Path
    original_code: str
    patched_code: str
    unified_diff: str
    message: str


class CodePatcher:
    """Safely applies LLM-generated code patches with AST syntax and assertion preservation guards."""

    def __init__(self, backup_dir: Path | str = Path(".heal_artifacts/backups")) -> None:
        self.backup_dir = Path(backup_dir)
        self._original_snapshots: dict[Path, str] = {}

    @staticmethod
    def count_assertions(source_code: str) -> tuple[int, int]:
        """Return (assert_stmt_count, playwright_expect_call_count) using Python AST."""
        tree = ast.parse(source_code)
        assert_count = 0
        expect_count = 0

        for node in ast.walk(tree):
            if isinstance(node, ast.Assert):
                assert_count += 1
            elif isinstance(node, ast.Call):
                func = node.func
                if isinstance(func, ast.Name) and func.id == "expect":
                    expect_count += 1
                elif isinstance(func, ast.Attribute) and func.attr == "expect":
                    expect_count += 1

        return assert_count, expect_count

    @classmethod
    def validate_code_safety(cls, original_code: str, patched_code: str) -> None:
        """Verify valid Python syntax and ensure no assert/expect statements were deleted."""
        try:
            orig_asserts, orig_expects = cls.count_assertions(original_code)
        except SyntaxError as exc:
            raise PatchValidationError(f"Original source code has invalid syntax: {exc}") from exc

        try:
            new_asserts, new_expects = cls.count_assertions(patched_code)
        except SyntaxError as exc:
            raise PatchValidationError(
                f"Patched code failed AST syntax validation: {exc}"
            ) from exc

        if new_asserts < orig_asserts or new_expects < orig_expects:
            raise PatchValidationError(
                "Safety violation: Patch attempts to remove or weaken test assertions "
                f"(original: {orig_asserts} assert / {orig_expects} expect -> "
                f"patched: {new_asserts} assert / {new_expects} expect)."
            )

    @staticmethod
    def _replace_snippet_preserving_indent(
        source_code: str,
        old_snippet: str,
        new_snippet: str,
    ) -> str:
        """Replace old_snippet with new_snippet, handling exact or indentation-normalized matches."""
        if not old_snippet.strip():
            raise PatchValidationError("old_snippet cannot be empty.")

        if old_snippet in source_code:
            return source_code.replace(old_snippet, new_snippet, 1)

        old_lines = [line.strip() for line in old_snippet.strip().splitlines() if line.strip()]
        new_lines = [line.strip() for line in new_snippet.strip().splitlines() if line.strip()]
        if not old_lines:
            raise PatchValidationError("old_snippet contains no non-empty lines.")

        source_lines = source_code.splitlines()
        window_len = len(old_lines)

        for idx in range(len(source_lines) - window_len + 1):
            candidate_slice = [line.strip() for line in source_lines[idx : idx + window_len]]
            if candidate_slice == old_lines:
                first_line = source_lines[idx]
                leading_ws = first_line[: len(first_line) - len(first_line.lstrip())]
                indented_replacement = [
                    f"{leading_ws}{line}" if line else "" for line in new_lines
                ]
                updated_lines = (
                    source_lines[:idx]
                    + indented_replacement
                    + source_lines[idx + window_len :]
                )
                trailing_newline = "\n" if source_code.endswith("\n") else ""
                return "\n".join(updated_lines) + trailing_newline

        raise PatchValidationError(
            f"Target snippet not found in source file: {old_snippet.strip()!r}"
        )

    @staticmethod
    def generate_unified_diff(
        original_code: str,
        patched_code: str,
        filename: str = "test_file.py",
    ) -> str:
        """Generate a standard unified diff string between original and patched code."""
        diff_lines = difflib.unified_diff(
            original_code.splitlines(keepends=True),
            patched_code.splitlines(keepends=True),
            fromfile=f"a/{filename}",
            tofile=f"b/{filename}",
            n=3,
        )
        return "".join(diff_lines)

    def apply_patch(self, plan: PatchPlan, base_dir: Path | None = None) -> PatchResult:
        """Validate and apply a PatchPlan to disk, returning a PatchResult with unified diff."""
        if not plan.can_heal:
            raise PatchValidationError(
                "Refusing to apply patch: PatchPlan.can_heal is False."
            )

        target_path = Path(plan.target_file)
        if base_dir is not None and not target_path.is_absolute() and not target_path.exists():
            target_path = base_dir / target_path
        target_path = target_path.resolve()

        if not target_path.exists():
            raise PatchValidationError(f"Target test file does not exist: {target_path}")

        current_code = target_path.read_text(encoding="utf-8")
        if target_path not in self._original_snapshots:
            self._original_snapshots[target_path] = current_code
            self.backup_dir.mkdir(parents=True, exist_ok=True)
            backup_file = self.backup_dir / f"{target_path.name}.orig"
            if not backup_file.exists():
                backup_file.write_text(current_code, encoding="utf-8")

        patched_code = self._replace_snippet_preserving_indent(
            current_code,
            plan.old_snippet,
            plan.new_snippet,
        )

        if patched_code == current_code:
            raise PatchValidationError("Patch produced no changes to target file.")

        self.validate_code_safety(current_code, patched_code)

        target_path.write_text(patched_code, encoding="utf-8")

        baseline_code = self._original_snapshots.get(target_path, current_code)
        rel_name = plan.target_file
        unified_diff = self.generate_unified_diff(baseline_code, patched_code, filename=rel_name)

        return PatchResult(
            applied=True,
            target_file=target_path,
            original_code=baseline_code,
            patched_code=patched_code,
            unified_diff=unified_diff,
            message=plan.explanation,
        )

    def rollback(self, target_file: str | Path) -> bool:
        """Restore a patched file back to its original unpatched contents."""
        target_path = Path(target_file).resolve()
        if target_path in self._original_snapshots:
            target_path.write_text(self._original_snapshots[target_path], encoding="utf-8")
            return True

        backup_file = self.backup_dir / f"{target_path.name}.orig"
        if backup_file.exists():
            target_path.write_text(backup_file.read_text(encoding="utf-8"), encoding="utf-8")
            return True

        return False
