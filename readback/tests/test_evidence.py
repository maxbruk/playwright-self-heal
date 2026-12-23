import json
from dataclasses import asdict
from pathlib import Path

import pytest

from audit import audit
from lab.cases import suite


def bundle():
    return json.loads(Path("evidence/results.json").read_text())


def test_case_definitions_and_published_scores():
    doc = bundle()
    assert doc["cases"] == json.loads(json.dumps([asdict(case) for case in suite()]))
    assert len(audit(doc)) == 5


@pytest.mark.parametrize("change", ["delete", "duplicate", "wrong", "fake verification"])
def test_broken_evidence(change):
    data = bundle()
    first = data["runs"][0]
    if change == "delete":
        data["runs"].pop()
    elif change == "duplicate":
        data["runs"].append(first)
    elif change == "wrong":
        first["writes"][0][-1] = "99"
    else:
        first["trace"].pop()
    with pytest.raises(ValueError, match=r"Missing|unexpected|literal-01"):
        audit(data)


@pytest.mark.parametrize("invalid", [None, True, 0, 2])
def test_audited_run_requires_one_update_per_completion(invalid):
    data = bundle()
    data["journal"] = "sqlite-v1"
    for row in data["runs"]:
        row["mutation_count"] = int(row["outcome"] == "completed")
    assert len(audit(data)) == 5
    data["runs"][0]["mutation_count"] = invalid
    with pytest.raises(ValueError, match="mutation count"):
        audit(data)
