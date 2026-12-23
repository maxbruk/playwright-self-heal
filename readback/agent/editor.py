"""An AT-SPI adapter for stock Mousepad. Its workspace contains only guest fixtures."""

import os
import re
import subprocess
from collections.abc import Callable
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from time import monotonic, sleep

import pyatspi as a11y
from gi.repository import GLib

from .controller import Request, Router, Stop, require
from .desktop import walk


def rewrite(text: str, goal: Request) -> str:
    """Prepare exactly one replacement, preserving every other byte of the displayed text."""
    lines = text.splitlines(keepends=True)
    require(lines and lines[0] == f"Field: {goal.field}\n", "Field mismatch")
    index = {}
    for i, line in enumerate(lines[1:], 1):
        match = re.fullmatch(r"([A-Z0-9-]{1,24}) = ([^\n\r]{1,48})\n", line)
        require(match is not None, "Malformed line")
        record, value = match.groups()
        require(record not in index, "Duplicate record")
        index[record] = (i, value)
    require(goal.record in index, "Missing record")
    pos, old = index[goal.record]
    require(old == goal.before, "Stale edit")
    lines[pos] = f"{goal.record} = {goal.after}\n"
    return "".join(lines)


def visible(node) -> bool:
    return node.getState().contains(a11y.STATE_SHOWING)


def until(check: Callable, stage: str):
    end = monotonic() + 3
    while monotonic() < end:
        try:
            result = check()
            if result:
                return result
        except GLib.Error:
            pass
        sleep(0.015)
    raise Stop(f"Timeout during {stage}")


class Editor:
    def __init__(self, pid: int, title: str):
        self.pid = pid
        self.title = title

    def window(self, dirty: bool):
        frames = [
            frame
            for app in a11y.Registry.getDesktop(0)
            if app and app.get_process_id() == self.pid
            for frame in app
            if frame and visible(frame)
        ]
        require(len(frames) <= 1, "Unexpected dialog")
        if not frames or frames[0].name != ("*" if dirty else "") + self.title:
            return None
        return frames[0]

    def observe(self, dirty: bool):
        window = self.window(dirty)
        if window is None:
            return None
        editors = [
            node for node in walk(window) if node.getRole() == a11y.ROLE_TEXT and visible(node)
        ]
        require(len(editors) <= 1, "Ambiguous editor")
        if not editors:
            return None
        control = editors[0]
        text = control.queryText().getText(0, -1)
        if not text:
            return None
        return control, text

    def read(self, dirty: bool = False) -> str:
        return until(lambda: self.observe(dirty), "document read")[1]

    def type_draft(self, original: str, target: str) -> None:
        entry, value = until(lambda: self.observe(False), "focus")
        require(value == original, "Changed before edit")
        state = entry.getState()
        require(
            state.contains(a11y.STATE_EDITABLE) and state.contains(a11y.STATE_FOCUSED),
            "Editor is not focused and editable",
        )
        require(entry.queryEditableText().setTextContents(target), "Edit rejected")
        require(self.read(True) == target, "Draft mismatch")

    def menu(
        self, role, name: str, expected: str, *, on_dispatch: Callable[[], None] | None = None
    ) -> None:
        def find():
            window = self.window(True)
            if window is None:
                return None
            nodes = [
                x
                for x in walk(window)
                if x.getRole() == role and visible(x) and x.name.strip() == name
            ]
            require(len(nodes) <= 1, "Ambiguous menu item")
            return nodes[0] if nodes else None

        node = until(find, name)
        require(node.getState().contains(a11y.STATE_ENABLED), "Inactive menu item")
        require(self.read(True) == expected, "Draft changed while opening menu")
        action = node.queryAction()
        require(action.nActions == 1 and action.getName(0) == "click", "Unexpected action")
        if on_dispatch is not None:
            on_dispatch()
        require(action.doAction(0), "Menu action refused")


@contextmanager
def document(work: Path, name: str):
    require(
        work.parent == Path("/tmp") and work.name.startswith("rb-") and not work.is_symlink(),
        "Invalid fixture directory",
    )
    require(re.fullmatch(r"[A-Za-z]{1,20}", name) is not None, "Invalid document name")
    path = work / (name + ".txt")
    require(path.is_file() and not path.is_symlink(), "Missing fixture")
    require(
        os.getenv("HOME") == "/tmp" and os.getenv("DISPLAY", "").startswith(":"), "Guest required"
    )
    a11y.Registry.getDesktop(0)
    with subprocess.Popen(["mousepad", "--disable-server", str(path)]) as proc:
        try:
            yield Editor(proc.pid, f"~/{work.name}/{path.name} - Mousepad")
        finally:
            proc.terminate()
            proc.wait(timeout=3)


@dataclass
class FileReceipt:
    state: str = "deferred"
    reason: str = ""
    route: str = ""
    opened: list[str] = field(default_factory=list)
    saves: int = 0
    reopened: bool = False

    def begin_save(self) -> None:
        require(self.saves == 0, "Duplicate Save")
        self.saves = 1
        self.state = "uncertain"


def edit(
    work: Path,
    names: tuple[str, ...],
    goal: Request,
    router: Router,
    capture: Callable | None = None,
) -> FileReceipt:
    result = FileReceipt()
    try:
        result.route, order = router.route(goal.field, names)
        for name in order:
            result.opened.append(name)
            with document(work, name) as editor:
                before = editor.read()
                if before.partition("\n")[0] != f"Field: {goal.field}":
                    continue
                draft = rewrite(before, goal)
                if capture:
                    capture("before")
                editor.type_draft(before, draft)
                if capture:
                    capture("draft")
                editor.menu(a11y.ROLE_MENU, "File", draft)
                editor.menu(a11y.ROLE_MENU_ITEM, "Save", draft, on_dispatch=result.begin_save)
                require(result.saves == 1, "Save was not dispatched")
                require(editor.read() == draft, "Unexpected text after Save")
            with document(work, name) as fresh:
                result.reopened = True
                require(fresh.read() == draft, "Reopen mismatch")
                if capture:
                    capture("reopened")
            result.state = "verified"
            if router.mode in ("index", "reuse"):
                router.learned[goal.field, tuple(sorted(names))] = name
            return result
        raise Stop("Field not found")
    except (Stop, GLib.Error) as error:
        result.reason = str(error)
        return result
