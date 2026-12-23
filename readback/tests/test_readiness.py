"""Deterministic boundary checks. Wall-clock GTK trials run separately."""

from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from agent import desktop
from agent.controller import Stop, View

SCREEN = View(("Review",), ("Save",), ())


@pytest.fixture
def clock(monkeypatch):
    instant = SimpleNamespace(now=0.0)

    def advance(seconds):
        assert 0 < seconds <= desktop.POLL_SECONDS
        instant.now += seconds

    monkeypatch.setattr(desktop, "monotonic", lambda: instant.now)
    monkeypatch.setattr(desktop, "sleep", advance)
    return instant


def button(*states):
    item = Mock()
    item.getState.return_value.contains.side_effect = states
    return item


def test_wait_for_same_button_and_recheck(clock, monkeypatch):
    ui = desktop.Desktop(1)
    item = button(False, False, True, True)
    resolve = Mock(return_value=item)
    monkeypatch.setattr(ui, "resolve", resolve)
    assert ui.save_control(SCREEN) is item
    assert clock.now == 2 * desktop.POLL_SECONDS
    assert resolve.call_count == 4
    item.queryAction.assert_not_called()


def test_no_delay_for_enabled_control(clock, monkeypatch):
    ui = desktop.Desktop(1)
    item = button(True, True)
    monkeypatch.setattr(ui, "resolve", Mock(return_value=item))
    assert ui.save_control(SCREEN) is item
    assert clock.now == 0


@pytest.mark.parametrize("fault", ["replaced", "review changed", "disabled again", "late", "stuck"])
def test_pending_validation_cannot_dispatch(fault, clock, monkeypatch):
    ui = desktop.Desktop(1)
    old = button(False, True, fault != "disabled again")
    if fault == "stuck":
        old.getState.return_value.contains.side_effect = None
        old.getState.return_value.contains.return_value = False

    def resolve(*_):
        if clock.now:
            if fault == "late":
                clock.now = desktop.SAVE_WAIT_SECONDS
            if fault == "replaced":
                return button(True)
            if fault == "review changed" and old.getState.call_count == 2:
                raise Stop("Screen changed")
        return old

    monkeypatch.setattr(ui, "resolve", resolve)
    dispatched = Mock()
    with pytest.raises(Stop, match=r"Screen changed|replaced|Disabled|deadline"):
        ui.press(SCREEN, "Save", on_dispatch=dispatched)
    dispatched.assert_not_called()
    assert ui.actions == 0
    old.queryAction.assert_not_called()
    assert clock.now <= desktop.SAVE_WAIT_SECONDS


def test_disabled_navigation_stops_without_wait(clock, monkeypatch):
    ui = desktop.Desktop(1)
    monkeypatch.setattr(ui, "resolve", Mock(return_value=button(False)))
    with pytest.raises(Stop, match="Disabled control"):
        ui.press(SCREEN, "Save")
    assert clock.now == 0
