"""Linux AT-SPI adapter. Bind to a single process and one visible window."""

from collections.abc import Callable
from time import monotonic, sleep

import pyatspi as a11y
from gi.repository import GLib

from .controller import Option, Stop, View, require

SAVE_WAIT_SECONDS = 0.8
POLL_SECONDS = 0.04

OPTION_ROLES = {
    a11y.ROLE_CHECK_BOX: "checkbox",
    a11y.ROLE_TOGGLE_BUTTON: "toggle",
    a11y.ROLE_RADIO_BUTTON: "radio",
}


def walk(node):
    yield node
    for child in node:
        if child is not None:
            yield from walk(child)


class Desktop:
    def __init__(self, pid: int, capture: Callable[[str], None] | None = None) -> None:
        self.pid = pid
        self.capture = capture
        self.actions = 0
        self.last = ""
        self.last_view = None

    def snapshot(self):
        desktop = a11y.Registry.getDesktop(0)
        frames = [
            frame
            for app in desktop
            if app and app.get_process_id() == self.pid
            for frame in app
            if frame and frame.getState().contains(a11y.STATE_SHOWING)
        ]
        if not frames:
            return None, []
        require(len(frames) == 1 and frames[0].name == "Dispatch", "Unexpected window")
        labels, buttons, entries, controls, options = [], [], [], [], []
        for node in walk(frames[0]):
            state = node.getState()
            if not state.contains(a11y.STATE_SHOWING):
                continue
            role = node.getRole()
            if role == a11y.ROLE_LABEL:
                labels.append(node.name)
            elif role == a11y.ROLE_PUSH_BUTTON:
                buttons.append(node.name)
                controls.append(node)
            elif role == a11y.ROLE_TEXT:
                entries.append((node.name, node.queryText().getText(0, -1)))
                controls.append(node)
            elif node is not frames[0] and not (role == a11y.ROLE_FILLER and not node.name):
                options.append(
                    Option(
                        kind=OPTION_ROLES.get(role, "unsupported"),
                        name=node.name,
                        active=state.contains(a11y.STATE_CHECKED)
                        or state.contains(a11y.STATE_PRESSED)
                        or state.contains(a11y.STATE_SELECTED),
                        mixed=state.contains(a11y.STATE_INDETERMINATE),
                        enabled=state.contains(a11y.STATE_ENABLED),
                    )
                )
        return View(tuple(labels), tuple(buttons), tuple(entries), tuple(options)), controls

    def read(self, screen: str) -> View:
        deadline = monotonic() + 2
        previous = None
        while monotonic() < deadline:
            try:
                view, _ = self.snapshot()
                if view and screen in view.labels and view.buttons and previous == view:
                    if self.capture and view != self.last_view:
                        self.capture("Draft" if screen == self.last == "Editor" else screen)
                    self.last_view = view
                    self.last = screen
                    return view
                previous = view
            except GLib.Error:
                previous = None
            sleep(0.01)
        raise Stop(f"Timed out waiting for {screen}")

    def resolve(self, view: View, name: str, role):
        current, controls = self.snapshot()
        require(current == view, "Screen changed")
        matches = [n for n in controls if n.getRole() == role and n.name == name]
        require(len(matches) == 1, "Need one matching control")
        return matches[0]

    def control(self, view: View, name: str, role):
        item = self.resolve(view, name, role)
        require(item.getState().contains(a11y.STATE_ENABLED), "Disabled control")
        return item

    def save_control(self, view: View):
        """Only observe while validation is pending. Never retry an action."""
        deadline = monotonic() + SAVE_WAIT_SECONDS
        item = self.resolve(view, "Save", a11y.ROLE_PUSH_BUTTON)
        current = item
        while not current.getState().contains(a11y.STATE_ENABLED):
            remaining = deadline - monotonic()
            require(remaining > 0, "Disabled control")
            sleep(min(POLL_SECONDS, remaining))
            require(monotonic() < deadline, "Disabled control")
            current = self.resolve(view, "Save", a11y.ROLE_PUSH_BUTTON)
            require(current == item, "Save control replaced")
        # The button may have become enabled partway through the snapshot.
        # Revalidate all fields after observing readiness.
        confirmed = self.control(view, "Save", a11y.ROLE_PUSH_BUTTON)
        require(confirmed == item, "Save control replaced")
        require(monotonic() < deadline, "Save readiness deadline expired")
        return confirmed

    def press(
        self, view: View, name: str, *, on_dispatch: Callable[[], None] | None = None
    ) -> None:
        try:
            item = (
                self.save_control(view)
                if name == "Save" and on_dispatch is not None
                else self.control(view, name, a11y.ROLE_PUSH_BUTTON)
            )
            action = item.queryAction()
            clicks = [i for i in range(action.nActions) if action.getName(i) == "click"]
            require(len(clicks) == 1, "Missing click action")
            if on_dispatch is not None:
                on_dispatch()
            self.actions += 1
            require(action.doAction(clicks[0]), "Click refused")
        except GLib.Error as error:
            raise Stop("Accessibility connection interrupted during click") from error

    def replace(self, view: View, name: str, value: str) -> None:
        item = self.control(view, name, a11y.ROLE_TEXT)
        require(item.getState().contains(a11y.STATE_EDITABLE), "Read-only field")
        self.actions += 1
        require(item.queryComponent().grabFocus(), "Could not focus")
        item = self.control(view, name, a11y.ROLE_TEXT)
        require(item.getState().contains(a11y.STATE_FOCUSED), "Lost focus")
        self.actions += 1
        require(item.queryEditableText().setTextContents(value), "Edit rejected")
