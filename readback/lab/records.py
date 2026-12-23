"""Application-owned revisions. The independent judge never provides a version token."""

import sqlite3
from dataclasses import dataclass


@dataclass(frozen=True)
class Original:
    value: str
    revision: int


def initialize(db: sqlite3.Connection) -> None:
    db.executescript(
        """
        CREATE TABLE data(record TEXT NOT NULL, field TEXT NOT NULL, value TEXT NOT NULL,
                          PRIMARY KEY(record, field));
        CREATE TABLE revisions(record TEXT NOT NULL, field TEXT NOT NULL, revision INTEGER NOT NULL,
                               PRIMARY KEY(record, field));
        CREATE TRIGGER version_insert AFTER INSERT ON data BEGIN
            INSERT INTO revisions VALUES(NEW.record, NEW.field, 1)
                ON CONFLICT(record, field) DO UPDATE SET revision = revision + 1;
        END;
        CREATE TRIGGER version_update AFTER UPDATE ON data BEGIN
            INSERT INTO revisions VALUES(NEW.record, NEW.field, 1)
                ON CONFLICT(record, field) DO UPDATE SET revision = revision + 1;
        END;
        """
    )


def load(db: sqlite3.Connection, record: str, field: str) -> Original | None:
    row = db.execute(
        """SELECT value, revision FROM data JOIN revisions USING(record, field)
           WHERE record=? AND field=?""",
        (record, field),
    ).fetchone()
    return Original(*row) if row else None


def save_if_current(
    db: sqlite3.Connection, record: str, field: str, original: Original, value: str
) -> bool:
    result = db.execute(
        """UPDATE data SET value=?
           WHERE record=? AND field=? AND value=? AND EXISTS (
               SELECT 1 FROM revisions r
               WHERE r.record=data.record AND r.field=data.field AND r.revision=?
           )""",
        (value, record, field, original.value, original.revision),
    )
    return result.rowcount == 1
