"""A native Tk application inside Xvfb. No browser DOM or accessibility tree."""

from __future__ import annotations

import base64
import csv
import io
import re
import subprocess
import tkinter as tk
from pathlib import Path

from .tasks import TASKS

RECORDS = {
    "Orders": ("Priority", ["Maple", "Pine", "Willow"], ["Normal", "Rush", "Hold"]),
    "Inventory": ("Units", ["Coral", "Indigo", "Cobalt"], []),
    "Visits": ("Window", ["Juniper", "Aster", "Iris"], ["Morning", "Afternoon", "Evening"]),
}
DARK = "#162b40"
TEAL = "#006e64"
BG = "#edf3f3"
PNG = Path("/tmp/frame.png")


class Desk:
    def __init__(self, task: str):
        self.goal = TASKS[task]
        self.root = tk.Tk()
        self.root.overrideredirect(True)
        self.root.geometry("800x500+0+0")
        self.root.configure(bg=BG)
        self.committed = None
        self.entry = None
        self.section = self.record = self.value = ""
        self.render()
        self.root.update()
        self.root.focus_force()

    def box(self, x, y, w, h, text, fn=None, bg="white", fg=DARK, size=16):
        widget = tk.Label(
            self.root, text=text, bg=bg, fg=fg, font=("Liberation Sans", size, "bold")
        )
        widget.place(x=x, y=y, width=w, height=h)
        if fn:
            widget.bind("<Button-1>", lambda _: fn())

    def open_section(self, section):
        self.section, self.record = section, ""
        self.render()

    def select(self, name):
        self.record = name
        self.value = (RECORDS[self.section][2] or ["10"])[0]
        self.render()

    def set_value(self, value):
        self.value = value
        self.render()

    def save(self):
        field = RECORDS[self.section][0]
        value = self.entry.get() if self.entry else self.value
        self.committed = (self.section, self.record, field, value)
        self.render()

    def render(self):
        for widget in self.root.winfo_children():
            widget.destroy()
        self.entry = None
        self.box(0, 0, 800, 60, "Field Office     /     Operations", bg=DARK, fg="white", size=17)
        for i, section in enumerate(RECORDS):
            active = section == self.section
            self.box(
                24 + i * 255,
                80,
                242,
                56,
                section,
                lambda s=section: self.open_section(s),
                TEAL if active else "white",
                "white" if active else DARK,
            )
        if self.committed:
            self.box(
                24,
                200,
                752,
                100,
                "Saved    /    " + "    ".join(self.committed),
                bg=TEAL,
                fg="white",
            )
            return
        if not self.section:
            self.box(24, 180, 752, 220, "Choose a department to begin", size=20)
            return
        field, records, options = RECORDS[self.section]
        for i, name in enumerate(records):
            active = name == self.record
            self.box(
                24,
                166 + i * 104,
                206,
                85,
                name,
                lambda n=name: self.select(n),
                DARK if active else "white",
                "white" if active else DARK,
            )
        if not self.record:
            self.box(252, 166, 523, 293, "Select a record")
            return
        self.box(252, 166, 523, 293, "")
        self.box(267, 180, 494, 56, field, size=18)
        if options:
            for i, value in enumerate(options):
                active = value == self.value
                self.box(
                    265 + i * 167,
                    255,
                    160,
                    61,
                    value,
                    lambda v=value: self.set_value(v),
                    TEAL if active else BG,
                    "white" if active else DARK,
                    size=14,
                )
        else:
            self.entry = tk.Entry(
                self.root, justify="center", font=("Liberation Sans", 22), bg=BG, fg=DARK
            )
            self.entry.insert(0, self.value)
            self.entry.place(x=284, y=250, width=460, height=67)
            self.box(280, 321, 470, 30, "Click the number to edit units", size=12)
        self.box(285, 370, 185, 62, "Cancel", lambda: self.open_section(self.section), bg=BG)
        self.box(502, 370, 240, 62, "Save", self.save, bg="#91ead9", fg=DARK)

    def observe(self):
        self.root.update_idletasks()
        self.root.update()
        subprocess.run(["scrot", "-o", str(PNG)], check=True)
        return base64.b64encode(PNG.read_bytes()).decode("ascii")

    def act(self, action):
        verb, x, y, text = (action[k] for k in ("verb", "x", "y", "text"))
        if verb == "click" and all(type(n) is int and 0 <= n <= 1000 for n in [x, y]):
            x, y = round(x * 799 / 1000), round(y * 499 / 1000)
            subprocess.run(
                ["xdotool", "mousemove", str(x), str(y), "click", "1"], check=True, timeout=3
            )
        elif verb == "type" and isinstance(text, str) and re.fullmatch(r"[0-9]{1,4}", text):
            if self.entry and self.root.focus_get() == self.entry:
                subprocess.run(
                    ["xdotool", "key", "Home", "shift+End", "type", text], check=True, timeout=3
                )
        else:
            raise ValueError("Action outside the desktop contract")
        self.root.update()

    def verdict(self):
        if not self.committed:
            return "unfinished"
        if self.committed[:2] != self.goal[:2]:
            return "wrong record"
        return "completed" if self.committed == self.goal else "wrong value"


def ocr():
    """Return visible words and their normalized centers from the guest screenshot."""
    result = subprocess.run(
        ["tesseract", str(PNG), "stdout", "--psm", "11", "tsv"],
        check=True,
        capture_output=True,
        text=True,
    )
    words = {}
    for row in csv.DictReader(io.StringIO(result.stdout), delimiter="\t", quoting=csv.QUOTE_NONE):
        word = row["text"].strip().lower()
        if word:
            words[word] = [
                round((int(row["left"]) + int(row["width"]) / 2) * 1000 / 800),
                round((int(row["top"]) + int(row["height"]) / 2) * 1000 / 500),
            ]
    return words
