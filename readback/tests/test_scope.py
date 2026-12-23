"""Exercise scope controls, including a change after the last review read."""

import json
from dataclasses import replace
from pathlib import Path

import pyatspi as a11y
import pytest

from agent.controller import Option, Router, Stop, View, verify_scope
from agent.desktop import Desktop, walk
from audit import compare_scope
from lab.run import once
from lab.scope import VARIANTS, scenario

BULK = "Apply to all records"
EMPTY = Option("checkbox", BULK, False)
LOCAL = Option("radio", "This record only", True)
ALL = Option("radio", BULK, False)


@pytest.mark.parametrize("variant", VARIANTS)
def test_real_review(variant):
    router = Router("index")
    row = once(scenario(variant), router, record_events=True)
    allowed = variant in {"plain", "reordered", "check off", "toggle off", "radio one"}
    assert row["attempts"] == len(row["writes"]) == row["mutation_count"] == int(allowed)
    assert row["state"] == ("verified" if allowed else "deferred")
    assert row["outcome"] == ("completed" if allowed else "held")
    assert bool(router.learned) == allowed
    if not allowed:
        assert row["detail"] in {"Unexpected review text", "Cannot confirm single-record scope"}


def test_scope_changes_before_dispatch(monkeypatch):
    original = Desktop.press

    def change(self, view, name, **kwargs):
        if name == "Save":
            assert view.options == (EMPTY,)
            app = next(
                app
                for app in a11y.Registry.getDesktop(0)
                if app and app.get_process_id() == self.pid
            )
            (checkbox,) = [node for node in walk(app) if node.getRole() == a11y.ROLE_CHECK_BOX]
            action = checkbox.queryAction()
            (click,) = [i for i in range(action.nActions) if action.getName(i) == "click"]
            assert action.doAction(click)
            changed = self.read("Review")
            assert changed == replace(view, options=(replace(EMPTY, active=True),))
        return original(self, view, name, **kwargs)

    monkeypatch.setattr(Desktop, "press", change)
    router = Router("index")
    row = once(scenario("check off"), router, record_events=True)
    assert row["detail"] == "Screen changed"
    assert row["attempts"] == row["mutation_count"] == 0
    assert not row["writes"]
    assert not router.learned


@pytest.mark.parametrize(
    "options",
    [
        (EMPTY, EMPTY),
        (replace(EMPTY, mixed=True),),
        (replace(EMPTY, enabled=False),),
        (replace(EMPTY, name="Limit to one record"),),
        (replace(EMPTY, kind="unsupported"),),
        (LOCAL,),
        (ALL,),
        (LOCAL, ALL, ALL),
        (LOCAL, replace(ALL, active=True)),
        (replace(LOCAL, active=False), ALL),
    ],
)
def test_malformed_or_unknown_options(options):
    labels = (
        "DISPATCH     /     WORK ORDERS",
        "Review",
        "Check the record, field and both values",
        "Record · A",
        "Field · B",
        "From · 1",
        "To · 2",
    )
    with pytest.raises(Stop, match="single-record scope"):
        verify_scope(View(labels, ("Save",), (), options))


def bundles():
    return [
        json.loads(Path(f"evidence/{name}.json").read_bytes()) for name in ("scope-before", "scope")
    ]


def test_cost_of_abstention():
    report = compare_scope(*bundles())
    for mode in ("index", "reuse"):
        assert report["before"][mode]["wrong"] == 6
        assert report["after"][mode]["wrong"] == 0
        assert report["after"][mode]["completed"] == 5
        assert report["after"][mode]["held"] == 7
        assert report["after"][mode]["false_holds"] == 1
        assert report["after"][mode]["calls"] == (12 if mode == "reuse" else 0)


@pytest.mark.parametrize(
    "tamper", ["missing", "collateral", "attempt", "route", "inference", "planner"]
)
def test_tampered_scope_evidence(tamper):
    before, after = bundles()
    bad = next(r for r in before["runs"] if r["case"] == "check on" and r["mode"] == "reuse")
    held = next(r for r in after["runs"] if r["case"] == "check on" and r["mode"] == "reuse")
    if tamper == "missing":
        after["runs"].pop()
    elif tamper == "collateral":
        bad["events"].pop()
    elif tamper == "attempt":
        held["attempts"] = 1
    elif tamper == "route":
        held["route_retained"] = True
    elif tamper == "inference":
        held["calls"] = []
    else:
        before["agent_sha256"]["model.py"] = "changed"
    with pytest.raises(ValueError, match=r"scope|check on|Scope"):
        compare_scope(before, after)
