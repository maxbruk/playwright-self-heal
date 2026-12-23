"""Exercise Save at the boundary between AT-SPI validation and action dispatch."""

import shutil
from dataclasses import replace

import pytest
from gi.repository import GLib
from pyatspi.action import Action

from agent.controller import Receipt, Router, Stop
from agent.editor import Editor, FileReceipt
from lab.cases import suite
from lab.run import once
from lab.transfer import attempt


@pytest.mark.parametrize(
    ("fault", "reason"),
    [("disabled save", "Disabled control"), ("ambiguous save", "Need one matching control")],
)
def test_review_passes_but_save_is_unavailable(fault, reason):
    router = Router("index")
    row = once(replace(suite()[0], fault=fault), router)
    assert row["trace"][-1] == "Confirmed all four review values"
    assert row["detail"] == reason
    assert row["state"] == "deferred"
    assert row["attempts"] == 0
    assert row["outcome"] == "held"
    assert row["writes"] == []
    assert not router.learned


@pytest.mark.skipif(shutil.which("mousepad") is None, reason="Requires Editor.Dockerfile")
def test_changed_draft_at_save_menu(monkeypatch):
    original = Editor.menu

    def change_buffer(self, role, name, expected, **kwargs):
        if name == "Save":
            entry, text = self.observe(True)
            assert entry.queryEditableText().setTextContents(text + "Changed during review\n")
        return original(self, role, name, expected, **kwargs)

    monkeypatch.setattr(Editor, "menu", change_buffer)
    router = Router("index")
    row = attempt(router, "Rates", "ordinary")
    assert row["reason"] == "Draft changed while opening menu"
    assert row["state"] == "deferred"
    assert row["saves"] == 0
    assert row["changed"] == []
    assert not router.learned


@pytest.mark.parametrize("receipt_type", [Receipt, FileReceipt])
def test_save_is_single_use(receipt_type):
    receipt = receipt_type()
    receipt.begin_save()
    with pytest.raises(Stop, match="Duplicate Save"):
        receipt.begin_save()


@pytest.mark.parametrize("failure", ["refused", "disconnected"])
def test_dispatch_failure_is_uncertain_and_never_retried(monkeypatch, failure):
    original = Action.doAction
    calls = []

    def interrupt(self, index):
        if self.obj.name.strip() == "Save":
            calls.append(index)
            if failure == "disconnected":
                raise GLib.Error("Simulated lost connection")
            return False
        return original(self, index)

    monkeypatch.setattr(Action, "doAction", interrupt)
    router = Router("index")
    row = once(suite()[0], router)
    assert len(calls) == 1
    assert row["state"] == "uncertain"
    assert row["attempts"] == 1
    assert row["outcome"] == "unconfirmed"
    assert row["writes"] == []
    assert not router.learned
