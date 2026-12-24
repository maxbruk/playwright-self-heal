"""Rehearse literal edits against a private copy. Emit only a fully validated batch."""

import json
import re
from collections.abc import Callable
from dataclasses import asdict, dataclass, replace

from agent.controller import Request, Router
from agent.ondemand import OnDemand

from .cases import Case


def unique_fields(items: list[tuple]) -> dict:
    if len(items) != len(dict(items)):
        raise ValueError("Repeated key")
    return dict(items)


def checked(name: str) -> str:
    if (
        not isinstance(name, str)
        or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9 ._/-]{0,23}", name)
        or name.endswith(" ")
    ):
        raise ValueError("Use a short field, section or record label")
    return name


def parse(raw: bytes) -> tuple[dict, tuple, list[Request]]:
    if len(raw) > 65536:
        raise ValueError("Input too large")
    data = json.loads(raw, object_pairs_hook=unique_fields)
    if type(data) is not dict or set(data) != {"records", "sections", "edits"}:
        raise ValueError("Expected records, sections and edits")
    records, sections, edits = data["records"], data["sections"], data["edits"]
    if not isinstance(records, dict) or not 1 <= len(records) <= 4:
        raise ValueError("Provide one to four records")
    if not isinstance(sections, dict) or not 1 <= len(sections) <= 4:
        raise ValueError("Provide one to four sections")
    if not isinstance(edits, list) or not 1 <= len(edits) <= 16:
        raise ValueError("Provide one to sixteen edits")
    menu = tuple((checked(section), checked(field)) for section, field in sections.items())
    fields = set(sections.values())
    if len(fields) != len(menu):
        raise ValueError("Repeated field")
    for key, row in records.items():
        checked(key)
        if not isinstance(row, dict) or set(row) != fields:
            raise ValueError("Record schema mismatch")
        for value in row.values():
            if (
                not isinstance(value, str)
                or not 1 <= len(value) <= 48
                or not value.isprintable()
                or value != value.strip()
            ):
                raise ValueError("Expected short literal values")
    goals = []
    for edit in edits:
        if not isinstance(edit, dict) or set(edit) != {"record", "field", "before", "after"}:
            raise ValueError("Malformed edit")
        goal = Request(**edit)
        if goal.record not in records or goal.field not in fields:
            raise ValueError("Target missing")
        if any((g.record, g.field) == (goal.record, goal.field) for g in goals):
            raise ValueError("Duplicate target")
        goals.append(goal)
    return records, menu, goals


@dataclass(frozen=True)
class Preflight:
    requested: int
    stale_edits: tuple[int, ...]

    @property
    def ready(self) -> bool:
        return not self.stale_edits

    def check(self) -> dict:
        return {
            "ready": self.ready,
            "requested": self.requested,
            "stale_edits": list(self.stale_edits),
        }

    def finish(self, receipts: list[dict], records: dict | None = None) -> dict:
        confirmed = sum(verified(row) for row in receipts)
        released = self.ready and confirmed == len(receipts) == self.requested
        if (records is not None) != released:
            raise ValueError("Only a fully verified batch can return records")
        if (
            self.ready
            and not released
            and (
                not receipts
                or len(receipts) > self.requested
                or verified(receipts[-1])
                or confirmed != len(receipts) - 1
            )
        ):
            raise ValueError("Invalid stopped batch")
        if not self.ready and receipts:
            raise ValueError("Stale input cannot have desktop receipts")
        stopped_at = None
        if released:
            status = "released"
        elif not self.ready:
            status = "stale_input"
        else:
            stopped_at = len(receipts)
            status = stop_reason(receipts[-1])
        summary = {
            "status": status,
            "requested": self.requested,
            "verified": confirmed,
            "stale_edits": list(self.stale_edits),
            "stopped_at": stopped_at,
            "not_run": list(range(len(receipts) + 1, self.requested + 1)),
            "actions": sum(row["actions"] for row in receipts),
            "save_attempts": sum(row["attempts"] for row in receipts),
            "row_changes": sum(row["mutation_count"] for row in receipts),
        }
        result = {"released": released, "summary": summary, "receipts": receipts}
        if released:
            result["records"] = records
        return result


def verified(row: dict) -> bool:
    return row["state"] == "verified" and row["outcome"] == "completed"


def stop_reason(row: dict) -> str:
    if row["outcome"] == "wrong":
        return "effect_mismatch"
    if row["state"] == "conflict":
        return "conflict"
    if row["attempts"] or row["outcome"] == "unconfirmed":
        return "unconfirmed"
    return "held"


def preflight(records: dict, goals: list[Request]) -> Preflight:
    # parse() guarantees distinct targets. No earlier edit can make a stale one valid.
    stale = tuple(i for i, g in enumerate(goals, 1) if records[g.record][g.field] != g.before)
    return Preflight(len(goals), stale)


def output(result: dict, *, summary_only: bool, model: OnDemand | None = None) -> dict:
    if summary_only:
        # Construct the compact output explicitly. Full receipts contain input literals.
        result = {"released": result["released"], "summary": result["summary"]}
    if model is not None:
        result = {**result, "model": model.usage()}
    return result


def validate_execution_flags(flags: list[str]) -> None:
    if len(flags) != len(set(flags)) or set(flags) - {"--qwen", "--summary"}:
        raise ValueError("Expected batch --check or batch [--qwen] [--summary]")


def screen_input(raw: bytes, flags: list[str]) -> dict | None:
    """Resolve input-only decisions before allocating a display or loading the planner."""
    if flags != ["--check"]:
        validate_execution_flags(flags)
    records, _, goals = parse(raw)
    review = preflight(records, goals)
    if flags == ["--check"]:
        return review.check()
    if review.ready:
        return None
    return output(
        review.finish([]),
        summary_only="--summary" in flags,
        model=OnDemand() if "--qwen" in flags else None,
    )


def rehearse(raw: bytes, router: Router, execute: Callable) -> dict:
    records, menu, goals = parse(raw)
    review = preflight(records, goals)
    if not review.ready:
        return review.finish([])
    working = replace(router, learned=router.learned.copy())
    log = []
    for i, goal in enumerate(goals, 1):
        case = Case(f"edit-{i}", goal, menu, tuple(records))
        result = execute(case, working, records=records)
        log.append({"request": asdict(goal), **result})
        if not verified(result):
            return review.finish(log)
        records[goal.record][goal.field] = goal.after
    result = review.finish(log, records)
    router.learned.update(working.learned)
    return result
