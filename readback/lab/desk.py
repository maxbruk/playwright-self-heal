"""Dispatch, a separate native GTK process backed by SQLite."""

import json
import sqlite3
import sys
from pathlib import Path

import gi

from .records import Original, load, save_if_current


def widgets():
    gi.require_version("Gtk", "3.0")
    gi.require_version("Gdk", "3.0")
    from gi.repository import Gdk, Gtk

    return Gdk, Gtk


Gdk, Gtk = widgets()
STYLE = b"""
window { background:#eff3f7; color:#10243b; font: 16px 'DejaVu Sans'; }
#top { background:#11273d; color:#99ece1; font-size:14px; font-weight:bold; padding:16px 28px; }
#title { font-weight:bold; font-size:26px; padding-bottom:4px; }
#note { color:#52657b; font-size:14px; }
#body { padding:20px 32px; }
button { color:#13304d; background:#fff; border:1px solid #cedbe3;
 border-radius:7px; padding:7px 16px; box-shadow:none; font-weight:bold; }
button:disabled { color:#94a3ae; }
#primary { background:#16645e; color:#fff; border:0; text-shadow:none; }
entry { font-size:21px; padding:8px 12px; }
check, radio { background:#fff; border:2px solid #657b8f; min-height:17px; min-width:17px; }
check:checked, radio:checked, check:indeterminate {
 -gtk-icon-source:none; background:#b24320; border-color:#b24320; box-shadow: inset 0 0 0 3px #fff;
}
check:indeterminate { background:#cf8412; }
checkbutton:checked, button:checked { color:#952f10; font-weight:bold; background:#ffe7ce; }
"""


class Desk:
    def __init__(self, config: dict, db: str) -> None:
        self.db = sqlite3.connect(db)
        self.menu = config["menu"]
        self.fault = config["fault"]
        self.rows = config["rows"]
        provider = Gtk.CssProvider()
        provider.load_from_data(STYLE)
        Gtk.StyleContext.add_provider_for_screen(Gdk.Screen.get_default(), provider, 600)
        Gtk.Settings.get_default().set_property("gtk-enable-animations", False)
        self.window = Gtk.Window(title="Dispatch")
        self.window.set_decorated(False)
        self.window.set_default_size(760, 460)
        self.window.connect("destroy", Gtk.main_quit)
        self.home()
        self.window.present()

    def page(self, name: str, note: str) -> None:
        if child := self.window.get_child():
            child.destroy()
        outer = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        self.window.add(outer)
        header = Gtk.Label(label="DISPATCH     /     WORK ORDERS", xalign=0)
        header.set_name("top")
        outer.add(header)
        self.box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        self.box.set_name("body")
        outer.add(self.box)
        self.label(name, "title")
        self.label(note, "note")

    def label(self, text: str, style: str = "line") -> None:
        item = Gtk.Label(label=text, xalign=0)
        item.set_name(style)
        self.box.add(item)

    def button(self, text: str, fn, *args, primary: bool = False):
        button = Gtk.Button(label=text)
        if primary:
            button.set_name("primary")
        button.connect("clicked", lambda _: fn(*args))
        self.box.add(button)
        return button

    def home(self, conflict: bool = False) -> None:
        self.page("Records", "Choose a work order")
        if conflict:
            self.label("Save conflict · Record changed")
        for row in self.rows:
            self.button(row, self.sections, row)
        self.window.show_all()

    def sections(self, row: str) -> None:
        self.page("Sections", "Choose a section to inspect")
        self.label("Record · " + row)
        for label, field in self.menu:
            self.button(label, self.edit, row, field)
        self.window.show_all()

    def edit(self, row: str, field: str) -> None:
        self.page("Editor", "Changes stay in the draft until you review and save")
        if self.fault == "record swap":
            row = next(r for r in self.rows if r != row)
        original = load(self.db, row, field)
        if original is None:
            self.home(conflict=True)
            return
        self.label("Record · " + row)
        self.label("Field · " + field)
        entry = Gtk.Entry()
        entry.set_text(original.value)
        entry.get_accessible().set_name(field)
        self.box.add(entry)
        if self.fault == "truncate":
            entry.set_max_length(2)
        if self.fault == "locked":
            entry.set_editable(False)
        if self.fault == "focus lost":
            entry.connect("notify::has-focus", self.redirect_focus)
        self.button("Review", self.review, row, field, original, entry, primary=True)
        self.back = self.button("Back", self.sections, row)
        self.back.grab_focus()
        self.window.show_all()

    def redirect_focus(self, entry, _) -> None:
        if entry.has_focus():
            self.back.grab_focus()

    def review(self, row: str, field: str, original: Original, entry) -> None:
        value = entry.get_text()
        self.page("Review", "Check the record, field and both values")
        if self.fault == "review drift":
            value += "0"
        self.label("Record · " + row)
        self.label("Field · " + field)
        values = ["From · " + original.value, "To · " + value]
        if self.fault == "scope reordered":
            values.reverse()
        for text in values:
            self.label(text)
        self.bulk = self.review_scope()
        save = self.button("Save", self.save, row, field, original, value, primary=True)
        if self.fault.startswith("validation "):
            from .validation import start

            start(self, save, (row, field, original, value))
        if self.fault == "disabled save":
            save.set_sensitive(False)
        if self.fault == "ambiguous save":
            self.button("Save", self.save, row, field, original, value)
        self.window.show_all()

    def review_scope(self):
        label = "Apply to all records"
        if self.fault in ("scope warning", "scope hint"):
            bulk = self.fault == "scope warning"
            self.label("This update affects all records" if bulk else "Working offline")
            return lambda: bulk
        if self.fault in ("scope radio all", "scope radio one"):
            local = Gtk.RadioButton.new_with_label_from_widget(None, "This record only")
            option = Gtk.RadioButton.new_with_label_from_widget(local, label)
            self.box.add(local)
            option.set_active(self.fault == "scope radio all")
        elif self.fault in ("scope toggle on", "scope toggle off"):
            option = Gtk.ToggleButton(label=label)
            option.set_active(self.fault == "scope toggle on")
        elif self.fault in (
            "scope check on",
            "scope check off",
            "scope mixed on",
            "scope locked on",
        ):
            option = Gtk.CheckButton(label=label)
            option.set_active(self.fault != "scope check off")
            option.set_inconsistent(self.fault == "scope mixed on")
            option.set_sensitive(self.fault != "scope locked on")
        else:
            return lambda: False
        self.box.add(option)
        return option.get_active

    def save(self, row: str, field: str, original: Original, value: str) -> None:
        conflict = False
        with self.db:
            if self.fault.startswith("validation "):
                from .validation import mark

                mark(self.db, "clicked")
            self.db.execute("INSERT INTO attempts VALUES(?,?,?)", (row, field, value))
            if self.fault != "dropped save":
                conflict = not save_if_current(self.db, row, field, original, value)
                if not conflict:
                    if self.bulk():
                        self.db.execute(
                            "UPDATE data SET value=? WHERE record<>? AND field=?",
                            (value, row, field),
                        )
                    self.inject_fault(row, field, value)
        self.home(conflict=conflict)

    def inject_fault(self, row: str, field: str, value: str) -> None:
        update = "UPDATE data SET value=? WHERE record=? AND field=?"
        if self.fault == "duplicate update":
            self.db.execute(update, (value, row, field))
        if self.fault in ("collateral change", "restored neighbor"):
            neighbor = next(key for key in self.rows if key != row)
            prior = load(self.db, neighbor, field)
            if prior is None:
                raise RuntimeError("Missing control record")
            self.db.execute(update, (value, neighbor, field))
            if self.fault == "restored neighbor":
                self.db.execute(update, (prior.value, neighbor, field))


if __name__ == "__main__":
    desk = Desk(json.loads(Path(sys.argv[1]).read_text()), sys.argv[2])
    Gtk.main()
