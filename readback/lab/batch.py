"""Rehearse literal edits against a private copy. Emit only a fully validated batch."""

import json
import re
from collections.abc import Callable
from dataclasses import asdict

from agent.controller import Request, Router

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


def rehearse(raw: bytes, router: Router, execute: Callable) -> dict:
    records, menu, goals = parse(raw)
    log = []
    for i, goal in enumerate(goals):
        case = Case(f"edit-{i + 1}", goal, menu, tuple(records))
        result = execute(case, router, records=records)
        log.append({"request": asdict(goal), **result})
        if result["state"] != "verified" or result["outcome"] != "completed":
            return {"released": False, "receipts": log}
        records[goal.record][goal.field] = goal.after
    return {"released": True, "receipts": log, "records": records}
