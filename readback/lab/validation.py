"""Simulate delayed form validation in the native GTK process. No signals go to the agent."""

import sqlite3
from time import monotonic_ns

DELAYS_MS: dict[str, int | None] = {
    "immediate": 0,
    "short": 175,
    "medium": 325,
    "long": 530,
    "late": 1600,
    "stalled": None,
    "expanded": 260,
    "replaced": 305,
    "duplicate": 240,
    "notice": 215,
}


def mark(db: sqlite3.Connection, phase: str) -> None:
    db.execute("INSERT INTO validation VALUES(?,?)", (phase, monotonic_ns()))


def start(desk, save, arguments: tuple) -> None:
    from gi.repository import GLib

    condition = desk.fault.removeprefix("validation ")
    delay = DELAYS_MS[condition]
    save.set_sensitive(False)
    with desk.db:
        desk.db.execute("CREATE TABLE validation(phase TEXT, time_ns INTEGER)")
        mark(desk.db, "start")

    def finish() -> bool:
        button = save
        if condition == "expanded":
            desk.label("This update affects all records")
            desk.bulk = lambda: True
        if condition == "notice":
            desk.label("Local validation complete")
        if condition in ("replaced", "duplicate"):
            if condition == "replaced":
                save.destroy()
            button = desk.button("Save", desk.save, *arguments, primary=True)
        button.set_sensitive(True)
        desk.window.show_all()
        with desk.db:
            mark(desk.db, "ready")
        return False

    if delay == 0:
        finish()
    elif delay is not None:
        GLib.timeout_add(delay, finish)
