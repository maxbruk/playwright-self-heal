"""Create the accessible GitHub chart and a self-contained, offline HTML report."""

from __future__ import annotations

import argparse
import base64
import hashlib
import json
import re
import zipfile
from html import escape
from pathlib import Path

from .capture import ROOT
from .score import IDS, KINDS, ensure, report

ASSETS = ROOT.parents[1] / "docs" / "assets"
BUNDLE = ASSETS / "browser-and-desktop.zip"
TITLE = "Browser and desktop evaluation.html"
LABELS = {"rules": "Rules", "qwen": "Qwen4", "gemma": "Gemma 4", "inkling": "Inkling 2 Mini"}
WHITE = "#f2f6f7"
MUTED = "#b0c4d0"
PASS = "#62dfbd"
MISS = "#ff816f"
ALARM = "#f6c264"
OTHER = "#b7a3f2"


def graphic(data):
    models, desktop = data["models"], data["desktop"]
    parts = [
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1240 680" width="1240" height="680" role="img" aria-labelledby="title desc">',
        '<title id="title">Verified outcomes for browser failures and desktop tasks</title>',
    ]
    desc = " ".join(
        f"{LABELS[m]}: {models[m]['ok']} of 48 browser cases, {desktop[m]['ok']} of 8 desktop tasks."
        for m in IDS
    )
    parts.append(f'<desc id="desc">{escape(desc)}</desc>')

    def block(x, y, w, h, color, r=3):
        parts.append(f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="{r}" fill="{color}"/>')

    def text(x, y, label, size=20, fill=WHITE, bold=False, anchor="start"):
        weight = "bold" if bold else "normal"
        parts.append(
            f'<text x="{x}" y="{y}" fill="{fill}" font-family="Arial,Helvetica,sans-serif" font-size="{size}" text-anchor="{anchor}" font-weight="{weight}">{escape(str(label))}</text>'
        )

    block(0, 0, 1240, 680, "#0d2030", 22)
    for i, h in enumerate([14, 22, 30]):
        block(44 + 11 * i, 57 - h, 7, h, PASS, 2)
    text(91, 54, "PLAYWRIGHT SELF-HEAL   /   LOCAL EVALUATION", 18, PASS, True)
    text(1195, 54, "BASALT    ·    RTX 5070 Ti", 18, MUTED, True, "end")
    text(44, 115, "48 browser failures. Which fixes held up?", 45, WHITE, True)
    text(
        45,
        156,
        "Each cell is one case. Repairs must pass the original assertion in a fresh browser context.",
        23,
        MUTED,
    )
    names = ["Renamed", "Lookalike", "Pending", "Outage", "Missing", "Wrong result"]
    for i, label in enumerate(names):
        text(254 + 112 * i, 213, label, 17, MUTED, True, "middle")
    for x, t in [(982, "Verified"), (1081, "Missed¹"), (1194, "Median")]:
        text(x, 213, t, 18, MUTED, True, "end")
    block(45, 227, 1150, 1, "#345061", 0)
    for i, m in enumerate(IDS):
        item = models[m]
        y = 247 + i * 52
        text(45, y + 23, LABELS[m], 21, WHITE, True)
        for j, kind in enumerate(KINDS):
            keys = sorted(
                (k for k, c in data["cases"].items() if c["kind"] == kind),
                key=lambda k: data["cases"][k]["flow"],
            )
            for p, k in enumerate(keys):
                result = item["rows"][k]
                color = (
                    PASS
                    if result["passed"]
                    else {"missed defect": MISS, "false alarm": ALARM}.get(result["outcome"], OTHER)
                )
                x = 207 + j * 112 + p * 12
                block(x, y, 10, 29, color, 2)
                if not result["passed"]:
                    block(x + 2, y + 13, 6, 3, "#0d2030", 0)
        text(
            982,
            y + 24,
            f"{item['ok']}/48",
            25,
            PASS if item["ok"] == max(s["ok"] for s in models.values()) else WHITE,
            True,
            "end",
        )
        text(1081, y + 23, f"{item['miss']}/24", 21, WHITE, False, "end")
        timing = item["p50"]
        value = (
            f"{timing / 1000:.2f} s"
            if timing >= 1000
            else (f"{timing:.0f} ms" if timing >= 1 else f"{timing} ms")
        )
        text(1194, y + 23, value, 21, WHITE, False, "end")
    for x, label, color in [
        (45, "Verified", PASS),
        (175, "Missed defect", MISS),
        (355, "False alarm", ALARM),
        (522, "Other error", OTHER),
    ]:
        block(x, 463, 14, 14, color, 4)
        text(x + 23, 477, label, 18, MUTED)
    text(1194, 477, "¹ Product defects the system failed to flag", 18, MUTED, False, "end")
    block(28, 508, 1184, 146, "#193449", 15)
    text(48, 547, "8 desktop tasks", 26, WHITE, True)
    text(
        1194,
        546,
        "Saved the correct record and value   /   7 actions maximum",
        19,
        MUTED,
        False,
        "end",
    )
    for i, m in enumerate(IDS):
        x = 49 + i * 292
        text(x, 590, "OCR rules" if m == "rules" else LABELS[m], 20, WHITE, True)
        text(x + 247, 590, f"{desktop[m]['ok']}/8", 23, WHITE, True, "end")
        for j, e in enumerate(desktop[m]["episodes"].values()):
            color = PASS if e["verdict"] == "completed" else OTHER
            block(x + 31 * j, 606, 27, 18, color, 4)
    return ("\n".join(parts) + "\n</svg>\n").encode()


def build(data, frames):
    needed = set()
    for d in data["desktop"].values():
        for e in d["episodes"].values():
            needed.add(e["final"])
            needed.update(s["frame"] for s in e["trace"])
    ensure(needed == set(frames), "Frame list differs from desktop traces")
    for name, b64 in frames.items():
        image = base64.b64decode(b64, validate=True)
        ensure(
            image.startswith(b"\x89PNG\r\n\x1a\n")
            and hashlib.sha256(image).hexdigest()[:18] + ".png" == name,
            "Wrong frame",
        )
    payload = json.dumps(
        {**data, "frames": frames}, ensure_ascii=False, separators=(",", ":")
    ).replace("<", r"\u003c")
    template = (ROOT / "template.html").read_text(encoding="utf-8")
    ensure(template.count("__DATA__") == 1, "Bad template")
    return template.replace("__DATA__", payload).encode()


def read_bundle():
    with zipfile.ZipFile(BUNDLE) as z:
        ensure(
            z.namelist() == [TITLE] and z.getinfo(TITLE).file_size < 10_000_000,
            "Unexpected bundle contents",
        )
        return z.read(TITLE)


def bundled_frames(content):
    payload = re.search(rb'id="payload">(.+?)</script>', content)
    return json.loads(payload.group(1))["frames"]


def export(source=None, output=None, check=False):
    data = report()
    if source:
        files = {e["final"] for d in data["desktop"].values() for e in d["episodes"].values()}
        files.update(
            s["frame"]
            for d in data["desktop"].values()
            for e in d["episodes"].values()
            for s in e["trace"]
        )
        frames = {}
        for name in sorted(files):
            ensure(re.fullmatch("[a-f0-9]{18}.png", name), "Unexpected frame name")
            frames[name] = base64.b64encode((source / "frames" / name).read_bytes()).decode()
    else:
        frames = bundled_frames(read_bundle())
    content = build(data, frames)
    chart = graphic(data)
    svg = ASSETS / "field.svg"
    if check:
        ensure(read_bundle() == content, "Stale HTML report")
        ensure(svg.read_text(encoding="utf-8") == chart.decode(), "Stale README chart")
    else:
        svg.write_bytes(chart)
        with zipfile.ZipFile(BUNDLE, "w") as z:
            z.writestr(
                zipfile.ZipInfo(TITLE), content, compress_type=zipfile.ZIP_DEFLATED, compresslevel=9
            )
    if output:
        (output / TITLE).write_bytes(content)
    print(len(frames), "verified frames,", len(content), "HTML bytes")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--source", type=Path)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--check", action="store_true")
    export(**vars(parser.parse_args()))
