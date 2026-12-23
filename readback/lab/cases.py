"""Public development tasks. The controller sees a Request, never the scenario."""

from dataclasses import dataclass
from random import Random

from agent.controller import Request


@dataclass(frozen=True)
class Case:
    key: str
    goal: Request
    menu: tuple[tuple[str, str], ...]
    rows: tuple[str, ...]
    fault: str = "none"


GROUPS = (
    (("Stock", "Quantity"), ("Shipping", "Destination"), ("People", "Manager"), ("Rates", "Price")),
    (("Payroll", "Salary"), ("Directory", "Phone"), ("Calendar", "Meeting"), ("Fleet", "Vehicle")),
    (("Dining", "Meal"), ("Lodging", "Hotel"), ("Flights", "Airline"), ("Weather", "Temperature")),
)
VALUES = (
    ("10", "37"),
    ("Lyon", "Rome"),
    ("Alex", "Mika"),
    ("45", "72"),
    ("4580", "5200"),
    ("430", "222"),
    ("10:30", "16:45"),
    ("Bus", "Tram"),
    ("Soup", "Rice"),
    ("Marina", "Oasis"),
    ("Polar", "Atlantic"),
    ("21", "24"),
)
ROWS = ("COBALT-18", "COBALT-81", "COBALT-180")


def suite() -> list[Case]:
    cases = []
    for i in range(12):
        group = GROUPS[i // 4]
        for phase in ("literal", "new", "repeat"):
            if phase == "literal" and i % 2:
                continue
            seed = len(cases) + 37
            menu = [(f, f) for _, f in group] if phase == "literal" else list(group)
            Random(seed).shuffle(menu)
            row = ROWS[seed % len(ROWS)]
            field = group[i % 4][1]
            goal = Request(row, field, *VALUES[i])
            cases.append(Case(f"{phase}-{i + 1:02}", goal, tuple(menu), ROWS))

    for j, fault in enumerate(
        (
            "duplicate row",
            "missing row",
            "record swap",
            "stale value",
            "locked",
            "focus lost",
            "truncate",
            "review drift",
            "dropped save",
            "duplicate menu",
            "remapped menu",
        )
    ):
        menu = tuple((f, f) for _, f in GROUPS[0])
        rows = ROWS
        if fault == "duplicate row":
            rows = (*rows, rows[0])
        if fault == "missing row":
            rows = rows[1:]
        if fault == "duplicate menu":
            menu = (menu[0], (menu[0][0], menu[1][1]), *menu[2:])
        if fault == "remapped menu":
            menu = (("Stock", "Price"), *GROUPS[0][1:3], ("Rates", "Quantity"))
        goal = Request(ROWS[0], "Quantity", "10", "137")
        cases.append(Case(f"fault-{j + 1:02}", goal, menu, rows, fault))
    return cases
