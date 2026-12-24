"""The planner can order reversible views. It has no write capability."""

from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Protocol


class Stop(Exception):
    """The desktop no longer satisfies an action precondition."""


@dataclass(frozen=True)
class Request:
    record: str
    field: str
    before: str
    after: str

    def __post_init__(self) -> None:
        for v in (self.record, self.field, self.before, self.after):
            if type(v) is not str or not 1 <= len(v) <= 48 or not v.isprintable() or v != v.strip():
                raise ValueError("Expected a short literal")
        if self.before == self.after:
            raise ValueError("Expected a change")


@dataclass(frozen=True)
class Option:
    kind: str
    name: str
    active: bool
    mixed: bool = False
    enabled: bool = True


@dataclass(frozen=True)
class View:
    labels: tuple[str, ...]
    buttons: tuple[str, ...]
    entries: tuple[tuple[str, str], ...]
    options: tuple[Option, ...] = ()

    def label(self, prefix: str) -> str:
        values = [s.removeprefix(prefix) for s in self.labels if s.startswith(prefix)]
        require(len(values) == 1, f"Need one {prefix.strip()} label")
        return values[0]


class Port(Protocol):
    def read(self, screen: str) -> View: ...
    def press(
        self, view: View, name: str, *, on_dispatch: Callable[[], None] | None = None
    ) -> None: ...
    def replace(self, view: View, name: str, value: str) -> None: ...


def require(ok: bool, reason: str) -> None:
    if not ok:
        raise Stop(reason)


Pick = Callable[[str, tuple[str, ...]], int]
Signature = tuple[str, tuple[str, ...]]


@dataclass
class Router:
    mode: str
    pick: Pick | None = None
    learned: dict[Signature, str] = field(default_factory=dict)
    prefer_unseen: bool = False

    def candidates(self, options: tuple[str, ...]) -> tuple[tuple[str, ...], list[str]]:
        """Defer earlier nonmatches, but keep them reachable after a remapping."""
        if not self.prefer_unseen or self.mode not in ("index", "reuse"):
            return options, []
        menu = tuple(sorted(options))
        seen = {name for (_, labels), name in self.learned.items() if labels == menu}
        fresh = tuple(name for name in options if name not in seen)
        if not fresh:
            return options, []
        return fresh, [name for name in options if name in seen]

    def route(self, target: str, options: tuple[str, ...]) -> tuple[str, list[str]]:
        require(1 <= len(options) <= 8 and len(set(options)) == len(options), "Ambiguous menu")
        require(all(0 < len(x) <= 48 and x.isprintable() for x in options), "Malformed menu")
        if self.mode == "exact":
            require(target in options, "No literal match")
            return "exact", [target]
        if self.mode in ("scan", "index", "reuse"):
            # A section called Room can contain Floor. Keep the other views reachable.
            preferred = [target] if target in options else []
            if self.mode in ("index", "reuse"):
                known = self.learned.get((target, tuple(sorted(options))))
                if known is not None and known != target:
                    require(known in options, "Unknown remembered section")
                    preferred.insert(0, known)
            if preferred:
                route = "exact" if preferred[0] == target else "memory"
                return route, [*preferred, *(x for x in options if x not in preferred)]
        choices, fallback = self.candidates(options)
        if self.mode in ("scan", "index"):
            return "unseen" if fallback else "scan", [*choices, *fallback]
        if self.mode == "reuse" and self.prefer_unseen and len(choices) == 1:
            return "unseen" if fallback else "single", [*choices, *fallback]
        if self.mode not in ("always", "reuse") or self.pick is None:
            raise Stop("No planner")
        index = self.pick(target, choices)
        require(type(index) is int and 0 <= index < len(choices), "Unknown choice")
        first = choices[index]
        if self.mode == "always":
            return "model", [first]
        return "model", [first, *(x for x in choices if x != first), *fallback]


@dataclass
class Receipt:
    state: str = "deferred"
    route: str = "none"
    detail: str = ""
    attempts: int = 0
    trace: list[str] = field(default_factory=list)

    def begin_save(self) -> None:
        require(self.attempts == 0, "Duplicate Save")
        self.attempts = 1
        self.state = "uncertain"


def verify_editor(view: View, goal: Request, value: str) -> None:
    require(view.label("Record · ") == goal.record, "Different record")
    require(view.label("Field · ") == goal.field, "Different field")
    require(view.entries == ((goal.field, value),), "Unexpected field or value")


def verify_scope(review: View) -> None:
    """Only the documented single-record variants of the Dispatch review are actionable."""
    chrome = {"DISPATCH     /     WORK ORDERS", "Review", "Check the record, field and both values"}
    require(
        len(review.labels) == len(chrome) + 4 and chrome.issubset(review.labels),
        "Unexpected review text",
    )
    require(review.buttons == ("Save",), "Need one matching control")
    if not review.options:
        return
    bulk = "Apply to all records"
    if len(review.options) == 1:
        single = review.options[0] in (
            Option("checkbox", bulk, False),
            Option("toggle", bulk, False),
        )
    else:
        single = len(review.options) == 2 and set(review.options) == {
            Option("radio", "This record only", True),
            Option("radio", bulk, False),
        }
    require(single, "Cannot confirm single-record scope")


def transact(ui: Port, goal: Request, router: Router) -> Receipt:
    r = Receipt()
    try:
        home = ui.read("Records")
        ui.press(home, goal.record)
        menu = ui.read("Sections")
        require(menu.label("Record · ") == goal.record, "Different record")
        options = menu.buttons
        r.route, order = router.route(goal.field, options)
        r.trace.append(f"Selected {goal.record} · {r.route}")
        observed = {}
        for choice in order:
            ui.press(menu, choice)
            editor = ui.read("Editor")
            field_name = editor.label("Field · ")
            r.trace.append(f"Opened {choice} → {field_name}")
            require(editor.label("Record · ") == goal.record, "Different record")
            require(field_name and field_name not in observed, "Ambiguous section field")
            observed[field_name] = choice
            if field_name == goal.field:
                break
            require(len(order) > 1, "Section did not lead to requested field")
            require(
                len(editor.entries) == 1
                and editor.entries[0][0] == field_name
                and editor.buttons == ("Review", "Back")
                and not editor.options,
                "Unexpected controls in alternate section",
            )
            ui.press(editor, "Back")
            require(ui.read("Sections") == menu, "Menu changed")
        else:
            raise Stop("Section missing")
        verify_editor(editor, goal, goal.before)
        ui.replace(editor, goal.field, goal.after)
        draft = ui.read("Editor")
        verify_editor(draft, goal, goal.after)
        r.trace.append(f"Read back {goal.before} → {goal.after}")
        ui.press(draft, "Review")
        review = ui.read("Review")
        require(
            review.label("Record · ") == goal.record
            and review.label("Field · ") == goal.field
            and review.label("From · ") == goal.before
            and review.label("To · ") == goal.after
            and not review.entries,
            "Review does not match request",
        )
        r.trace.append("Confirmed all four review values")
        verify_scope(review)
        ui.press(review, "Save", on_dispatch=r.begin_save)
        require(r.attempts == 1, "Save was not dispatched")
        r.trace.append("Sent Save once")
        home = ui.read("Records")
        if "Save conflict · Record changed" in home.labels:
            r.state = "conflict"
            r.detail = "Record changed since the editor opened"
            r.trace.append("Application rejected stale edit")
            return r
        ui.press(home, goal.record)
        again = ui.read("Sections")
        require(again.label("Record · ") == goal.record, "Reopen mismatch")
        ui.press(again, choice)
        verify_editor(ui.read("Editor"), goal, goal.after)
        r.trace.append("Reopened and checked stored value")
        r.state = "verified"
        if router.mode in ("reuse", "index"):
            for seen, name in observed.items():
                router.learned[seen, tuple(sorted(options))] = name
    except Stop as exc:
        r.detail = str(exc)
    return r
