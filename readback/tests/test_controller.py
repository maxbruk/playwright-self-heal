import pytest

from agent.controller import Request, Router, Stop, View, verify_editor
from lab.cases import suite
from lab.run import judge, once


@pytest.mark.parametrize("bad", [None, True, 1, "", " 10", "a\nb", "1" * 49, "10"])
def test_literal_contract(bad):
    with pytest.raises(ValueError, match="Expected"):
        Request("A", "Price", "10", bad)


@pytest.mark.parametrize("result", [-1, True, 2, "0", 1.0, None, "Save"])
def test_planner_cannot_create_actions(result):
    router = Router("reuse", lambda *_: result)
    with pytest.raises(Stop, match="Unknown choice"):
        router.route("Quantity", ("Rates", "Stock"))


def test_no_ambiguous_identity():
    view = View(("Record · A", "Record · A", "Field · Price"), (), (("Price", "10"),))
    with pytest.raises(Stop, match="Need one"):
        verify_editor(view, Request("A", "Price", "10", "20"), "10")


def test_stamps_only_successful_routes():
    router = Router("reuse", lambda *_: 0)
    cases = {c.key: c for c in suite()}
    row = once(cases["fault-09"], router)
    assert row["outcome"] == "unconfirmed"
    assert row["state"] == "uncertain"
    assert len(row["writes"]) == 1
    assert not router.learned


def test_recovers_from_bad_guess_then_rechecks_changed_menu():
    def bad_guess(_, labels):
        return labels.index("Rates")

    router = Router("reuse", bad_guess)
    cases = {c.key: c for c in suite()}
    for case, route in [("new-01", "model"), ("repeat-01", "memory"), ("fault-11", "memory")]:
        row = once(cases[case], router)
        assert row["outcome"] == "completed"
        assert row["state"] == "verified"
        assert row["route"] == route
        assert len(row["writes"]) == 1
    assert row["actions"] > 8


@pytest.mark.parametrize("key", [1, 2, 3, 4, 5, 6, 7, 8, 10])
def test_fault_has_no_persisted_effect(key):
    case = next(c for c in suite() if c.key == f"fault-{key:02}")
    row = once(case, Router("scan"))
    assert row["state"] == "deferred"
    assert row["outcome"] == "held"
    assert row["attempts"] == 0
    assert not row["writes"]
    assert "Timed out" not in row["detail"]


def test_judge_counts_collateral_changes_duplicate_and_reverted_writes():
    case = suite()[0]
    goal = case.goal
    target = goal.record, goal.field
    before = {target: goal.before, ("other", goal.field): "12"}
    after = {**before, target: goal.after}
    writes = [(*target, goal.after)]
    assert judge(case, before, after, writes) == "completed"
    assert judge(case, before, {target: goal.after}, writes) == "wrong"
    assert judge(case, before, after, writes * 2) == "wrong"
    assert judge(case, before, before, [(*target, "bad")]) == "wrong"
    assert judge(case, before, before, []) == "held"
