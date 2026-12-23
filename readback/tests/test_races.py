"""Evidence from two connections to a disposable database under a real GTK window."""

import json
import sqlite3
from contextlib import closing
from pathlib import Path

import pytest

from audit import audit_races
from lab import journal
from lab.races import SCENARIOS, run
from lab.records import initialize, load, save_if_current


@pytest.mark.parametrize("scenario", SCENARIOS)
def test_live_interleaving_matches_published_result(scenario):
    recorded = json.loads(Path("evidence/races.json").read_text())
    expected = next(row for row in recorded if row["scenario"] == scenario)
    result = run(scenario)
    assert result["passed"]
    assert json.loads(json.dumps(result)) == expected


def test_reject_extra_write_even_when_other_writer_supplied_requested_value():
    rows = json.loads(Path("evidence/races.json").read_text())
    prior = json.loads(Path("evidence/races-before.json").read_text())
    audit_races(rows)
    audit_races(prior, baseline=True)
    i = SCENARIOS.index("same as request")
    rows[i]["application_operations"] = prior[i]["application_operations"]
    with pytest.raises(ValueError, match="same as request"):
        audit_races(rows)


@pytest.mark.parametrize(
    "change", ["delete", "same value", "different value", "replace", "restore"]
)
def test_stale_expected_value_does_not_write(change, tmp_path):
    path = tmp_path / "store.db"
    with closing(sqlite3.connect(path)) as first, closing(sqlite3.connect(path)) as second:
        initialize(first)
        with first:
            first.execute("INSERT INTO data VALUES ('R','A','10')")
        original = load(first, "R", "A")
        assert original is not None
        journal.watch(first)
        with second:
            if change == "delete":
                second.execute("DELETE FROM data")
            elif change == "replace":
                second.execute("INSERT OR REPLACE INTO data VALUES ('R','A','10')")
            elif change == "same value":
                second.execute("UPDATE data SET value='10'")
            else:
                second.execute("UPDATE data SET value='19'")
                if change == "restore":
                    second.execute("UPDATE data SET value='10'")
        before = journal.read(first)
        with first:
            won = save_if_current(first, "R", "A", original, "37")
        assert not won
        assert journal.read(first) == before


def test_rolled_back_edit_and_different_field_do_not_cancel_valid_save(tmp_path):
    path = tmp_path / "store.db"
    with closing(sqlite3.connect(path)) as first, closing(sqlite3.connect(path)) as second:
        initialize(first)
        with first:
            first.execute("INSERT INTO data VALUES ('R','A','10'), ('R','B','15')")
        original = load(first, "R", "A")
        assert original is not None
        second.execute("UPDATE data SET value='99' WHERE field='A'")
        second.rollback()
        with second:
            second.execute("UPDATE data SET value='17' WHERE field='B'")
        with first:
            won = save_if_current(first, "R", "A", original, "37")
        assert won
        assert second.execute("SELECT value FROM data ORDER BY field").fetchall() == [
            ("37",),
            ("17",),
        ]
