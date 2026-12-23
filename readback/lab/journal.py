"""Observe committed mutations independently of the GTK application's Save log."""

import sqlite3
from dataclasses import dataclass

from agent.controller import Request


@dataclass(frozen=True)
class Mutation:
    operation: str
    old_record: str | None
    old_field: str | None
    old_value: str | None
    new_record: str | None
    new_field: str | None
    new_value: str | None


def watch(db: sqlite3.Connection) -> None:
    db.executescript(
        """
        CREATE TABLE mutations(
            operation, old_record, old_field, old_value, new_record, new_field, new_value
        );
        CREATE TRIGGER observe_update AFTER UPDATE ON data BEGIN
            INSERT INTO mutations VALUES
                ('update', OLD.record, OLD.field, OLD.value, NEW.record, NEW.field, NEW.value);
        END;
        CREATE TRIGGER observe_insert AFTER INSERT ON data BEGIN
            INSERT INTO mutations VALUES
                ('insert', NULL, NULL, NULL, NEW.record, NEW.field, NEW.value);
        END;
        CREATE TRIGGER observe_delete AFTER DELETE ON data BEGIN
            INSERT INTO mutations VALUES
                ('delete', OLD.record, OLD.field, OLD.value, NULL, NULL, NULL);
        END;
        """
    )


def read(db: sqlite3.Connection) -> list[Mutation]:
    return [Mutation(*row) for row in db.execute("SELECT * FROM mutations ORDER BY rowid")]


def assess(goal: Request, snapshot_verdict: str, events: list[Mutation]) -> str:
    if snapshot_verdict == "completed":
        expected = Mutation(
            "update", goal.record, goal.field, goal.before, goal.record, goal.field, goal.after
        )
        return "completed" if events == [expected] else "wrong"
    return "wrong" if events else snapshot_verdict
