"""AST-validated code patch generator, assertion guard, and unified diff applicator."""

from __future__ import annotations

import ast
import copy
import difflib
import hashlib
import json
import re
from collections import Counter
from dataclasses import dataclass
from pathlib import Path

from playwright_heal.models import PatchPlan

TRIVIAL_CATCHALL_SELECTORS: frozenset[str] = frozenset(
    {"body", "html", "*", ":root", "div", "span"}
)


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


class _ExpectTargetReplacer(ast.NodeTransformer):
    """Replace the inner expect(...) call with a placeholder to compare outer matcher contracts."""

    def __init__(self, target_call: ast.Call) -> None:
        self._target_call = target_call

    def visit_Call(self, node: ast.Call) -> ast.AST:
        if node is self._target_call:
            return ast.Name(id="__EXPECT_TARGET__", ctx=ast.Load())
        return self.generic_visit(node)


class _LocatorNormalizer(ast.NodeTransformer):
    """Mask literal Playwright lookups so every other AST node must stay identical."""

    methods = frozenset(
        {
            "locator",
            "get_by_label",
            "get_by_text",
            "get_by_test_id",
            "get_by_role",
            "get_by_placeholder",
            "get_by_alt_text",
            "get_by_title",
        }
    )

    def visit_Call(self, node: ast.Call) -> ast.AST:
        if (
            isinstance(node.func, ast.Attribute)
            and isinstance(node.func.value, ast.Name)
            and node.func.attr in self.methods
            and len(node.args) == 1
            and isinstance(node.args[0], ast.Constant)
            and isinstance(node.args[0].value, str)
            and all(
                kw.arg in {"name", "exact"}
                and isinstance(kw.value, ast.Constant)
                and isinstance(kw.value.value, (bool, str))
                for kw in node.keywords
            )
        ):
            return ast.Attribute(value=node.func.value, attr="<locator>", ctx=ast.Load())
        return self.generic_visit(node)


class CodePatcher:
    """Safely applies LLM-generated code patches with AST syntax and assertion preservation guards."""

    def __init__(self, backup_dir: Path | str = Path(".heal_artifacts/backups")) -> None:
        self.backup_dir = Path(backup_dir)
        self._original_snapshots: dict[Path, str] = {}

    @staticmethod
    def _is_expect_call(node: ast.AST) -> bool:
        if not isinstance(node, ast.Call):
            return False
        func = node.func
        if isinstance(func, ast.Name) and func.id == "expect":
            return True
        return isinstance(func, ast.Attribute) and func.attr == "expect"

    @classmethod
    def _unwrap_expect_root(cls, expr: ast.AST) -> ast.Call | None:
        """Return the root expect(...) Call node if expr is rooted in expect(...)."""
        if cls._is_expect_call(expr):
            return expr  # type: ignore[return-value]
        if isinstance(expr, ast.Attribute):
            return cls._unwrap_expect_root(expr.value)
        if isinstance(expr, ast.Call) and isinstance(expr.func, ast.Attribute):
            return cls._unwrap_expect_root(expr.func.value)
        return None

    @staticmethod
    def _is_tautological_assert(node: ast.Assert) -> bool:
        """Detect trivially true assert statements such as `assert True`, `assert 1`, or `assert 1 == 1`."""
        test = node.test
        if isinstance(test, ast.Constant) and bool(test.value):
            return True
        return (
            isinstance(test, ast.Compare)
            and len(test.ops) == 1
            and isinstance(test.ops[0], (ast.Eq, ast.Is))
            and len(test.comparators) == 1
            and ast.dump(test.left) == ast.dump(test.comparators[0])
        )

    @classmethod
    def _extract_assert_dumps(cls, tree: ast.AST, *, reject_tautologies: bool) -> list[str]:
        """Extract canonical AST dumps for all `assert` statements in the tree."""
        asserts: list[str] = []
        for node in ast.walk(tree):
            if isinstance(node, ast.Assert):
                if reject_tautologies and cls._is_tautological_assert(node):
                    raise PatchValidationError(
                        "Safety violation: Patch introduces a tautological assert statement."
                    )
                asserts.append(ast.dump(node))
        return asserts

    @classmethod
    def _extract_expect_contracts(cls, tree: ast.AST) -> tuple[list[str], list[str]]:
        """Extract (matcher_signatures, trivial_catchall_selectors_used) for Playwright expect() calls."""
        parent_map: dict[int, ast.AST] = {}
        for owner in ast.walk(tree):
            for child in ast.iter_child_nodes(owner):
                parent_map[id(child)] = owner

        signatures: list[str] = []
        catchalls: list[str] = []

        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            if not isinstance(node.func, ast.Attribute):
                continue
            expect_root = cls._unwrap_expect_root(node.func.value)
            if expect_root is None:
                continue

            # Only process the outermost Call in a chain (skip intermediate attribute links)
            parent = parent_map.get(id(node))
            if isinstance(parent, ast.Attribute) and isinstance(
                parent_map.get(id(parent)), ast.Call
            ):
                continue

            cloned = copy.deepcopy(node)
            if isinstance(cloned.func, ast.Attribute):
                root_in_clone = cls._unwrap_expect_root(cloned.func.value)
                if root_in_clone is not None:
                    normalized = _ExpectTargetReplacer(root_in_clone).visit(cloned)
                    signatures.append(ast.dump(normalized))

            for subnode in ast.walk(expect_root):
                if (
                    isinstance(subnode, ast.Call)
                    and isinstance(subnode.func, ast.Attribute)
                    and subnode.func.attr == "locator"
                    and subnode.args
                ):
                    first_arg = subnode.args[0]
                    if isinstance(first_arg, ast.Constant) and isinstance(first_arg.value, str):
                        sel = first_arg.value.strip().lower()
                        if sel in TRIVIAL_CATCHALL_SELECTORS:
                            catchalls.append(sel)

        return signatures, catchalls

    @classmethod
    def count_assertions(cls, source_code: str) -> tuple[int, int]:
        """Return (assert_stmt_count, playwright_expect_call_count) using Python AST."""
        tree = ast.parse(source_code)
        assert_count = 0
        expect_count = 0

        for node in ast.walk(tree):
            if isinstance(node, ast.Assert):
                assert_count += 1
            elif cls._is_expect_call(node):
                expect_count += 1

        return assert_count, expect_count

    @classmethod
    def validate_code_safety(cls, original_code: str, patched_code: str) -> None:
        """Verify valid Python syntax and enforce strict AST assertion preservation."""
        try:
            orig_tree = ast.parse(original_code)
            orig_asserts, orig_expects = cls.count_assertions(original_code)
        except SyntaxError as exc:
            raise PatchValidationError(f"Original source code has invalid syntax: {exc}") from exc

        try:
            new_tree = ast.parse(patched_code)
            new_asserts, new_expects = cls.count_assertions(patched_code)
        except SyntaxError as exc:
            raise PatchValidationError(f"Patched code failed AST syntax validation: {exc}") from exc

        if new_asserts < orig_asserts or new_expects < orig_expects:
            raise PatchValidationError(
                "Safety violation: Patch attempts to remove or weaken test assertions "
                f"(original: {orig_asserts} assert / {orig_expects} expect -> "
                f"patched: {new_asserts} assert / {new_expects} expect)."
            )

        orig_assert_dumps = Counter(cls._extract_assert_dumps(orig_tree, reject_tautologies=False))
        new_assert_dumps = Counter(cls._extract_assert_dumps(new_tree, reject_tautologies=True))
        for stmt_dump, count in orig_assert_dumps.items():
            if new_assert_dumps[stmt_dump] < count:
                raise PatchValidationError(
                    "Safety violation: Patch attempts to remove or weaken test assertions "
                    "(assert statement expression was altered)."
                )

        orig_sigs, orig_catchalls = cls._extract_expect_contracts(orig_tree)
        new_sigs, new_catchalls = cls._extract_expect_contracts(new_tree)
        orig_sig_counts = Counter(orig_sigs)
        new_sig_counts = Counter(new_sigs)
        for sig, count in orig_sig_counts.items():
            if new_sig_counts[sig] < count:
                raise PatchValidationError(
                    "Safety violation: Patch attempts to remove or weaken test assertions "
                    "(expect() matcher or expected value was modified)."
                )

        if Counter(new_catchalls) != Counter(orig_catchalls) and any(
            Counter(new_catchalls)[sel] > Counter(orig_catchalls)[sel] for sel in new_catchalls
        ):
            raise PatchValidationError(
                "Safety violation: Patch weakens expect() target to a catch-all selector."
            )

        original_structure = ast.dump(_LocatorNormalizer().visit(orig_tree))
        proposed_structure = ast.dump(_LocatorNormalizer().visit(new_tree))
        if original_structure != proposed_structure:
            raise PatchValidationError("Only literal locator changes are allowed.")

    @staticmethod
    def _replace_snippet_preserving_indent(
        source_code: str,
        old_snippet: str,
        new_snippet: str,
    ) -> str:
        """Replace old_snippet with new_snippet, handling exact or indentation-normalized matches."""
        if not old_snippet.strip():
            raise PatchValidationError("old_snippet cannot be empty.")

        if source_code.count(old_snippet) > 1:
            raise PatchValidationError("Ambiguous snippet: include surrounding context.")
        if old_snippet in source_code:
            return source_code.replace(old_snippet, new_snippet, 1)

        old_lines = [line.strip() for line in old_snippet.strip().splitlines() if line.strip()]
        new_lines = [line.strip() for line in new_snippet.strip().splitlines() if line.strip()]
        if not old_lines:
            raise PatchValidationError("old_snippet contains no non-empty lines.")

        source_lines = source_code.splitlines()
        window_len = len(old_lines)

        matches = [
            idx
            for idx in range(len(source_lines) - window_len + 1)
            if [line.strip() for line in source_lines[idx : idx + window_len]] == old_lines
        ]
        if len(matches) > 1:
            raise PatchValidationError("Ambiguous snippet: include surrounding context.")
        if matches:
            idx = matches[0]
            first_line = source_lines[idx]
            leading_ws = first_line[: len(first_line) - len(first_line.lstrip())]
            indented_replacement = [f"{leading_ws}{line}" if line else "" for line in new_lines]
            updated_lines = (
                source_lines[:idx] + indented_replacement + source_lines[idx + window_len :]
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

    @staticmethod
    def _backup_filename(target_path: Path) -> str:
        """Build a collision-free backup filename keyed by the resolved file path."""
        resolved = target_path.resolve()
        try:
            rel_str = resolved.relative_to(Path.cwd().resolve()).as_posix()
        except ValueError:
            rel_str = resolved.as_posix()
        slug = re.sub(r"[^a-zA-Z0-9_.-]", "_", rel_str.replace("/", "__"))
        digest = hashlib.sha256(resolved.as_posix().encode("utf-8")).hexdigest()[:8]
        return f"{slug[:80]}_{digest}.orig"

    def _index_path(self) -> Path:
        return self.backup_dir / "backup_index.json"

    def _read_backup_index(self) -> dict[str, str]:
        index_file = self._index_path()
        if not index_file.exists():
            return {}
        try:
            raw = json.loads(index_file.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                return {str(k): str(v) for k, v in raw.items()}
        except (OSError, json.JSONDecodeError):
            pass
        return {}

    def _record_backup(self, backup_filename: str, target_path: Path) -> None:
        index = self._read_backup_index()
        index[backup_filename] = str(target_path.resolve())
        self._index_path().write_text(json.dumps(index, indent=2), encoding="utf-8")

    def apply_patch(self, plan: PatchPlan, base_dir: Path | None = None) -> PatchResult:
        """Validate and apply a PatchPlan to disk, returning a PatchResult with unified diff."""
        if not plan.can_heal:
            raise PatchValidationError("Refusing to apply patch: PatchPlan.can_heal is False.")

        target_path = Path(plan.target_file)
        if base_dir is not None and not target_path.is_absolute() and not target_path.exists():
            target_path = base_dir / target_path
        target_path = target_path.resolve()

        if not target_path.exists():
            raise PatchValidationError(f"Target test file does not exist: {target_path}")

        current_code = target_path.read_text(encoding="utf-8")
        patched_code = self._replace_snippet_preserving_indent(
            current_code,
            plan.old_snippet,
            plan.new_snippet,
        )

        if patched_code == current_code:
            raise PatchValidationError("Patch produced no changes to target file.")

        self.validate_code_safety(current_code, patched_code)

        if target_path not in self._original_snapshots:
            self._original_snapshots[target_path] = current_code
            self.backup_dir.mkdir(parents=True, exist_ok=True)
            backup_name = self._backup_filename(target_path)
            backup_file = self.backup_dir / backup_name
            if not backup_file.exists():
                backup_file.write_text(current_code, encoding="utf-8")
            self._record_backup(backup_name, target_path)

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

    def accept(self, target_file: str | Path) -> None:
        """Keep the verified edit as the next rollback point. Reset still uses disk backups."""
        self._original_snapshots.pop(Path(target_file).resolve(), None)

    def rollback(self, target_file: str | Path) -> bool:
        """Restore a patched file back to its original unpatched contents."""
        target_path = Path(target_file).resolve()
        if target_path in self._original_snapshots:
            target_path.write_text(self._original_snapshots.pop(target_path), encoding="utf-8")
            return True

        keyed_backup = self.backup_dir / self._backup_filename(target_path)
        if keyed_backup.exists():
            target_path.write_text(keyed_backup.read_text(encoding="utf-8"), encoding="utf-8")
            return True

        legacy_backup = self.backup_dir / f"{target_path.name}.orig"
        if legacy_backup.exists():
            target_path.write_text(legacy_backup.read_text(encoding="utf-8"), encoding="utf-8")
            return True

        return False

    def restore_all_backups(self, target_dir: Path | None = None) -> list[str]:
        """Restore all backed-up test files under backup_dir (optionally scoped to target_dir)."""
        if not self.backup_dir.exists():
            return []

        restored: list[str] = []
        seen_backup_names: set[str] = set()
        resolved_target = target_dir.resolve() if target_dir is not None else None
        cwd = Path.cwd().resolve()

        for backup_name, orig_path_str in sorted(self._read_backup_index().items()):
            backup_file = self.backup_dir / backup_name
            if not backup_file.exists():
                continue
            seen_backup_names.add(backup_name)
            orig_path = Path(orig_path_str).resolve()
            if resolved_target is not None:
                in_target = orig_path == resolved_target or orig_path.is_relative_to(
                    resolved_target
                )
                if not in_target:
                    continue
            if orig_path.exists():
                orig_path.write_text(backup_file.read_text(encoding="utf-8"), encoding="utf-8")
                try:
                    restored.append(orig_path.relative_to(cwd).as_posix())
                except ValueError:
                    restored.append(orig_path.as_posix())

        # Support legacy *.orig files when target_dir is given
        if target_dir is not None:
            for backup_file in sorted(self.backup_dir.glob("*.orig")):
                if backup_file.name in seen_backup_names:
                    continue
                orig_name = backup_file.name.removesuffix(".orig")
                candidate = target_dir / orig_name
                if candidate.exists():
                    candidate.write_text(backup_file.read_text(encoding="utf-8"), encoding="utf-8")
                    restored.append(candidate.as_posix())

        return restored
