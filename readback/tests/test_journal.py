"""A correct UI readback can mask a defective Save."""

import json
import shutil
import sqlite3
from contextlib import closing
from dataclasses import replace
from pathlib import Path

import pytest

from agent.controller import Router
from audit import audit_controls
from lab import journal, transfer
from lab.batch import rehearse
from lab.cases import suite
from lab.run import once, seed


@pytest.mark.parametrize(
    ("fault", "count", "verdict"),
    [
        ("none", 1, "completed"),
        ("collateral change", 2, "wrong"),
        ("duplicate update", 2, "wrong"),
        ("restored neighbor", 3, "wrong"),
        ("dropped save", 0, "unconfirmed"),
    ],
)
def test_compare_control_to_public_trace(fault, count, verdict):
    router = Router("index")
    case = replace(suite()[0], fault=fault)
    row = once(case, router, record_events=True)
    assert row["state"] == ("verified" if count else "uncertain")
    assert row["attempts"] == len(row["writes"]) == 1
    assert row["outcome"] == verdict
    assert bool(router.learned) is (verdict == "completed")
    assert row["mutation_count"] == count
    published = json.loads(Path("evidence/controls.json").read_text())
    recorded = next(r for r in published["controls"] if r["fault"] == fault)
    assert row["events"] == recorded["events"]
    assert row["snapshot_verdict"] == recorded["snapshot_verdict"]


def test_controls_reject_missing_event():
    published = json.loads(Path("evidence/controls.json").read_text())
    audit_controls(published)
    published["controls"][3]["events"].pop()
    with pytest.raises(ValueError, match="restored neighbor"):
        audit_controls(published)


def test_cancelled_transaction_disappears_but_committed_delete_and_insert_are_visible():
    case = suite()[0]
    with closing(sqlite3.connect(":memory:")) as db:
        seed(db, case)
        journal.watch(db)
        db.execute("UPDATE data SET value='cancelled'")
        db.rollback()
        assert journal.read(db) == []
        with db:
            db.execute("INSERT INTO data VALUES ('TEMP', 'Quantity', '1')")
            db.execute("DELETE FROM data WHERE record='TEMP'")
        events = journal.read(db)
        assert [e.operation for e in events] == ["insert", "delete"]
        assert journal.assess(case.goal, "held", events) == "wrong"
        assert journal.assess(case.goal, "completed", []) == "wrong"


def test_failed_journal_blocks_release_and_preserves_earlier_memory():
    def broken_app(case, router, records):
        return once(replace(case, fault="restored neighbor"), router, records=records)

    existing = {("Other", ("Elsewhere",)): "Elsewhere"}
    router = Router("index", learned=existing.copy())
    result = rehearse(Path("example.json").read_bytes(), router, broken_app)
    assert not result["released"]
    assert "records" not in result
    assert len(result["receipts"]) == 1
    assert result["receipts"][0]["state"] == "verified"
    assert result["receipts"][0]["outcome"] == "wrong"
    assert router.learned == existing


@pytest.mark.skipif(shutil.which("mousepad") is None, reason="Requires Editor.Dockerfile")
def test_unexpected_file_blocks_route_learning(monkeypatch):
    original = transfer.edit

    def extra_file(work, *args):
        receipt = original(work, *args)
        (work / "extra.txt").write_text("Unexpected side effect")
        return receipt

    monkeypatch.setattr(transfer, "edit", extra_file)
    router = Router("index")
    row = transfer.attempt(router, "Rates", "ordinary")
    assert row["state"] == "verified"
    assert row["verdict"] == "failed"
    assert "extra.txt" in row["changed"]
    assert not router.learned
