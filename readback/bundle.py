"""Assemble a deterministic, offline Readback explorer from explicit public evidence files."""

import base64
import io
import json
import re
import zipfile
from dataclasses import asdict
from pathlib import Path

import audit
import costs
import ordering
import positions
import timelines
from audit import ensure
from lab.ordering import VARIANTS, scenarios

EVIDENCE = Path("evidence")
TABLES = (
    "scope",
    "scope-before",
    "readiness",
    "readiness-before",
    "races",
    "races-before",
    "controls",
    "mousepad",
    "rotation",
    "ordering",
    "costs",
)
PICTURES = ("scope-on", "scope-off", "mousepad-before", "mousepad-draft", "mousepad-reopened")
CHARTS = ("costs", "readiness", "positions", "ordering")


def picture(name: str, extension: str = "png") -> str:
    path = EVIDENCE / f"{name}.{extension}"
    mime = "svg+xml" if extension == "svg" else "png"
    data = path.read_text(encoding="utf-8").encode() if extension == "svg" else path.read_bytes()
    return f"data:image/{mime};base64," + base64.b64encode(data).decode("ascii")


def payload(data: dict) -> str:
    return json.dumps(data, separators=(",", ":")).replace("<", "\\u003c")


def paired_editor(rows: list[dict]) -> None:
    groups = [[r for r in rows if r["policy"] == mode] for mode in ("index", "reuse")]
    ensure(len(rows) == 18 and all(len(g) == 9 for g in groups), "Expected nine editor pairs")
    for earlier, later in zip(*groups, strict=True):
        ensure(
            all(earlier[k] == later[k] for k in ("target", "goal", "variant")),
            "Mismatched editor pair",
        )
        for row in (earlier, later):
            saved = row["variant"] == "ordinary"
            ensure(
                row["verdict"] == ("completed" if saved else "held") and row["matches_expected"],
                "Editor verdict",
            )
            ensure(row["saves"] == int(saved) and row["reopened"] is saved, "Editor receipt")
            ensure(
                row["changed"] == ([row["target"] + ".txt"] if saved else []),
                "Unexpected file change",
            )


def search_cases(groups: dict) -> dict:
    """Index the audited receipts by field, prior edits and menu condition."""
    fields = {}
    for seed, probes in scenarios():
        goal = probes[0].goal
        field = fields.setdefault(goal.field, {"goal": asdict(goal), "levels": []})
        keys = {name: probe.key for name, probe in zip(VARIANTS, probes, strict=True)}
        field["levels"].append({"seed": seed.key, **keys})
    return {
        "fields": fields,
        "actions": {
            mode: {
                variant: [groups[variant, mode, prefer]["actions"] for prefer in (False, True)]
                for variant in VARIANTS
            }
            for mode in ("index", "reuse")
        },
    }


def summaries(studies: dict) -> dict:
    paired_editor(studies["mousepad"]["runs"])
    audit.audit_controls(studies["controls"])
    audit.audit_races(studies["races-before"], baseline=True)
    audit.audit_races(studies["races"])
    scope = audit.compare_scope(studies["scope-before"], studies["scope"])
    timing = timelines.compare(studies["readiness-before"], studies["readiness"])
    choices, menu = positions.inspect(studies["rotation"])
    groups = ordering.summarize(studies["ordering"])
    charts = {
        "ordering": ordering.chart(groups),
        "positions": positions.draw(choices, menu),
        "costs": costs.draw(studies["costs"]),
        "readiness": timelines.draw(studies["readiness-before"], studies["readiness"]),
    }
    for name, svg in charts.items():
        ensure(svg == (EVIDENCE / f"{name}.svg").read_text(encoding="utf-8"), f"Stale {name} chart")
    return {
        "scope": scope,
        "readiness": timing,
        "rotation": menu,
        "ordering": search_cases(groups),
        "costs": costs.summary(studies["costs"]),
    }


def render() -> str:
    development = json.loads((EVIDENCE / "results.json").read_bytes())
    audit.audit(development)
    development["frames"] = {
        stage: picture(f"fault-08-{stage}")
        for stage in ("Records", "Sections", "Editor", "Draft", "Review")
    }
    studies = {table: json.loads((EVIDENCE / f"{table}.json").read_bytes()) for table in TABLES}
    studies["summary"] = summaries(studies)
    studies["images"] = {
        **{name: picture(name) for name in PICTURES},
        **{name: picture(name, "svg") for name in CHARTS},
    }
    template = Path("report.html").read_text(encoding="utf-8")
    slots = {
        "__EXPLORER_CSS__": Path("explorer.css").read_text(encoding="utf-8"),
        "__EXPLORER_JS__": Path("explorer.js").read_text(encoding="utf-8"),
        "__DATA__": payload(development),
        "__STUDIES__": payload(studies),
    }
    for tag in slots:
        if template.count(tag) != 1:
            raise ValueError(f"Missing or duplicate marker {tag}")
    # One pass keeps strings in the evidence from being interpreted as template markers.
    return re.sub("|".join(map(re.escape, slots)), lambda match: slots[match[0]], template)


def package() -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr(
            zipfile.ZipInfo("Readback.html"), render(), compress_type=zipfile.ZIP_DEFLATED
        )
    return buffer.getvalue()


def check(data: bytes) -> None:
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        if (
            archive.namelist() != ["Readback.html"]
            or archive.read("Readback.html") != render().encode()
        ):
            raise ValueError("Offline explorer is stale. Rebuild it with Report.Dockerfile.")


if __name__ == "__main__":
    check((EVIDENCE / "readback.zip").read_bytes())
    print("Offline explorer matches all published inputs")
