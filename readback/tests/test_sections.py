"""A section name suggests where to look. Only the editor identifies the field."""

from dataclasses import replace
from itertools import permutations
from pathlib import Path
from unittest.mock import Mock, call

import pytest

from agent.controller import Request, Router, Stop, View, transact
from lab.batch import parse, rehearse
from lab.cases import Case
from lab.run import once

SAMPLE = Path("example-sections.json").read_bytes()
RECORDS, MENU, GOALS = parse(SAMPLE)
FIRST = Case("room", GOALS[0], MENU, tuple(RECORDS))
OPTIONS = tuple(label for label, _ in MENU)
SIGNATURE = ("Room", tuple(sorted(OPTIONS)))


@pytest.mark.parametrize("mode", ["scan", "index", "reuse"])
def test_literal_and_remembered_choices_preserve_every_permutation(mode):
    planner = Mock(side_effect=AssertionError("Unexpected inference"))
    router = Router(mode, planner)
    for menu in permutations(OPTIONS):
        for target in menu:
            key = target, tuple(sorted(menu))
            for known in (None, *menu):
                router.learned = {} if known is None else {key: known}
                route, order = router.route(target, menu)
                if mode != "scan" and known and known != target:
                    assert route == "memory"
                    assert order[:2] == [known, target]
                else:
                    assert route == "exact"
                    assert order[0] == target
                assert sorted(order) == sorted(menu)
    planner.assert_not_called()


def test_single_choice_baselines_still_stop_after_one_choice():
    assert Router("exact").route("Room", OPTIONS) == ("exact", ["Room"])
    with pytest.raises(Stop, match="No literal match"):
        Router("exact").route("Rate", OPTIONS)
    assert Router("always", lambda *_: 2).route("Room", OPTIONS) == ("model", ["Guests"])
    row = once(FIRST, Router("exact"), records=RECORDS)
    assert row["outcome"] == "held"
    assert row["actions"] == 2
    assert row["attempts"] == row["mutation_count"] == 0


def test_invalid_memory_cannot_introduce_a_button():
    with pytest.raises(Stop, match="Unknown remembered section"):
        Router("index", learned={SIGNATURE: "Missing"}).route("Room", OPTIONS)


def test_matching_value_in_wrong_field_is_never_edited():
    router = Router("index")
    result = rehearse(SAMPLE, router, once)
    assert result["released"]
    first, second, third = result["receipts"]
    assert first["route"] == "exact"
    assert first["trace"][1:3] == ["Opened Room → Floor", "Opened Booking → Room"]
    assert second["route"] == "memory"
    assert second["trace"][1] == "Opened Booking → Room"
    assert (first["actions"], second["actions"]) == (10, 8)
    assert third["route"] == "scan"
    assert router.learned[SIGNATURE] == "Booking"
    for receipt, goal in zip(result["receipts"], GOALS, strict=True):
        assert receipt["mutation_count"] == receipt["attempts"] == 1
        assert receipt["writes"] == [(goal.record, goal.field, goal.after)]
    assert result["records"] == {
        "STAY-27": {"Floor": "3", "Room": "4", "Occupants": "2", "Rate": "105"},
        "STAY-72": {"Floor": "5", "Room": "7", "Occupants": "1", "Rate": "90"},
    }


def test_reordered_menu_with_stale_route_recovers_once_without_inference():
    planner = Mock(side_effect=AssertionError("Unexpected inference"))
    router = Router("reuse", planner, {SIGNATURE: "Booking"})
    menu = (MENU[3], MENU[2], ("Room", "Room"), ("Booking", "Floor"))
    row = once(replace(FIRST, menu=menu), router, records=RECORDS)
    assert row["trace"][1:3] == ["Opened Booking → Floor", "Opened Room → Room"]
    assert row["state"] == "verified"
    assert row["attempts"] == row["mutation_count"] == 1
    assert router.learned[SIGNATURE] == "Room"
    planner.assert_not_called()


@pytest.mark.parametrize(
    ("fault", "actions", "attempts"),
    [
        ("record swap", 2, 0),
        ("stale value", 4, 0),
        ("review drift", 7, 0),
        ("scope check on", 7, 0),
        ("dropped save", 10, 1),
    ],
)
def test_recovery_never_skips_write_guards(fault, actions, attempts):
    router = Router("index")
    row = once(replace(FIRST, fault=fault), router)
    assert row["outcome"] == ("unconfirmed" if attempts else "held")
    assert row["actions"] == actions
    assert row["attempts"] == attempts
    assert row["mutation_count"] == 0
    assert not router.learned


@pytest.mark.parametrize(
    ("buttons", "entries"),
    [
        (("Review", "Back"), (("Room", "3"),)),
        (("Review", "Back", "Delete"), (("Floor", "3"),)),
        (("Review", "Back"), (("Floor", "3"), ("Room", "3"))),
    ],
)
def test_inconsistent_alternate_editor_cannot_trigger_fallback(buttons, entries):
    ui = Mock()
    home = View(("Records",), ("B",), ())
    menu = View(("Sections", "Record · B"), OPTIONS, ())
    editor = View(("Editor", "Record · B", "Field · Floor"), buttons, entries)
    ui.read.side_effect = [home, menu, editor]
    receipt = transact(ui, Request("B", "Room", "3", "4"), Router("index"))
    assert receipt.detail == "Unexpected controls in alternate section"
    assert receipt.attempts == 0
    assert ui.press.call_args_list == [call(home, "B"), call(menu, "Room")]
    ui.replace.assert_not_called()


@pytest.mark.parametrize("changed", [False, True])
def test_stop_if_the_menu_changes_or_repeats_a_field(changed):
    ui = Mock()
    home = View(("Records",), ("B",), ())
    menu = View(("Sections", "Record · B"), OPTIONS, ())
    editor = View(("Editor", "Record · B", "Field · Floor"), ("Review", "Back"), (("Floor", "3"),))
    again = replace(menu, buttons=OPTIONS[::-1]) if changed else menu
    ui.read.side_effect = [home, menu, editor, again, editor]
    router = Router("index")
    receipt = transact(ui, Request("B", "Room", "3", "4"), router)
    assert receipt.detail == ("Menu changed" if changed else "Ambiguous section field")
    assert receipt.attempts == 0
    assert not router.learned
    ui.replace.assert_not_called()
