"""Ensure the downloadable explorer stays tied to the reviewed evidence."""

import io
import json
import zipfile
from pathlib import Path

import pytest

import bundle


def test_archive_matches_public_inputs():
    data = Path("evidence/readback.zip").read_bytes()
    bundle.check(data)
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        html = archive.read("Readback.html").decode()
    assert "default-src 'none'" in html
    assert "https://" not in html
    assert "__DATA__" not in html
    assert "__STUDIES__" not in html


def test_text_cannot_close_the_embedded_data_block():
    value = {"literal": "</script><b>sample</b>", "text": "Éditer → 記録"}
    text = bundle.payload(value)
    assert "<" not in text
    assert json.loads(text) == value


@pytest.mark.parametrize("extra_file", [False, True])
def test_stale_or_expanded_archive_fails(extra_file):
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("Readback.html", bundle.render() if extra_file else "outdated")
        if extra_file:
            archive.writestr("unrelated.txt", "extra")
    with pytest.raises(ValueError, match="stale"):
        bundle.check(buffer.getvalue())


def test_refuse_mismatched_editor_trials():
    rows = json.loads(Path("evidence/mousepad.json").read_bytes())["runs"]
    group = [r for r in rows if r["policy"] == "reuse"]
    group[0]["goal"]["after"] = "89"
    with pytest.raises(ValueError, match="Mismatched editor pair"):
        bundle.paired_editor(rows)
