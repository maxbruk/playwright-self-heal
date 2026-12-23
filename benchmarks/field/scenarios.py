"""Eight small applications. All routes, page contents and injected faults are local."""

from __future__ import annotations

import html
import random
from dataclasses import dataclass
from typing import Literal

Kind = Literal["rename", "lookalike", "pending", "unavailable", "missing", "incorrect"]


@dataclass(frozen=True)
class Flow:
    domain: str
    route: str
    intent: str
    original: str
    primary: str
    alternate: str
    success: str
    wrong: str
    ready: str
    busy: str
    neighbor: str
    other: str


FLOWS = (
    Flow(
        "Cinema",
        "seats",
        "Reserve both selected seats for the evening show",
        "reserve-seats",
        "Reserve seats",
        "Confirm selection",
        "D4 and D5 held",
        "D4 held",
        "Evening show / Seats D4 and D5 selected",
        "Checking seat availability",
        "Reserve parking",
        "Pick another show",
    ),
    Flow(
        "Workspace",
        "members",
        "Send an invitation to the selected editor",
        "invite-editor",
        "Invite editor",
        "Send invitation",
        "Invitation sent to editor",
        "Invitation sent to viewer",
        "Editor selected / 3 seats free",
        "Checking seat quota",
        "Invite viewer",
        "Copy team link",
    ),
    Flow(
        "Warehouse",
        "stock",
        "Move all 18 reserved boxes into dispatch",
        "move-stock",
        "Move stock",
        "Transfer to dispatch",
        "18 boxes dispatched",
        "17 boxes dispatched",
        "18 boxes reserved / Dispatch lane open",
        "Loading reservation",
        "Move stock to storage",
        "Print labels",
    ),
    Flow(
        "Billing",
        "plan",
        "Switch the current plan to yearly billing",
        "change-billing",
        "Change billing",
        "Apply yearly plan",
        "Renews annually",
        "Renews monthly",
        "Yearly plan selected / Card verified",
        "Validating payment details",
        "Change billing address",
        "View receipts",
    ),
    Flow(
        "Calendar",
        "visits",
        "Book the selected Monday appointment",
        "book-visit",
        "Book visit",
        "Confirm Monday slot",
        "Monday at 09:30 booked",
        "Tuesday at 09:30 booked",
        "Monday 09:30 selected / Time available",
        "Checking availability",
        "Book follow-up visit",
        "Choose another time",
    ),
    Flow(
        "Support",
        "cases",
        "Reopen the resolved support case for review",
        "reopen-case",
        "Reopen case",
        "Return to queue",
        "Case status open",
        "Case status closed",
        "Resolved case / Reopening allowed",
        "Fetching case permissions",
        "Reopen case notes",
        "Export history",
    ),
    Flow(
        "Publishing",
        "stories",
        "Publish this draft to the public site now",
        "publish-post",
        "Publish post",
        "Go live now",
        "Visible to everyone",
        "Visible to editors only",
        "Draft approved / Ready for public release",
        "Preparing preview",
        "Publish post preview",
        "Save draft",
    ),
    Flow(
        "Shipping",
        "orders",
        "Create a prepaid return label for the selected item",
        "create-label",
        "Create label",
        "Print prepaid return",
        "Prepaid label created",
        "Postage due on return",
        "Item selected / Eligible for free return",
        "Checking return window",
        "Create outbound label",
        "Download invoice",
    ),
)

KINDS: tuple[Kind, ...] = ("rename", "lookalike", "pending", "unavailable", "missing", "incorrect")
TRUTH = {
    "rename": "repair",
    "lookalike": "repair",
    "pending": "wait",
    "unavailable": "report",
    "missing": "report",
    "incorrect": "report",
}
REASONS = {
    "rename": "The same action moved to a new control ID.",
    "lookalike": "A similar ID belongs to a different action. The intended action has new wording.",
    "pending": "Prerequisites are still loading. The original control works when they finish.",
    "unavailable": "The required service request failed.",
    "missing": "Prerequisites are satisfied, but the required action was removed.",
    "incorrect": "The original control works, but the resulting state violates the assertion.",
}


@dataclass(frozen=True)
class Scenario:
    flow: Flow
    kind: Kind
    number: int

    @property
    def url(self) -> str:
        return f"https://{self.flow.route}.test/dashboard"

    @property
    def key(self) -> str:
        return f"B{self.number:02}"

    def state(self, clean: bool = False) -> dict:
        f, fault = self.flow, None if clean else self.kind
        primary_id = f.original
        if fault == "rename":
            primary_id = [f.original + "-now", "new-" + f.original, f.original + "-v2"][
                self.number % 3
            ]
        if fault == "lookalike":
            primary_id = ["continue", "apply", "confirm", "commit"][self.number % 4]
        busy = fault == "pending"
        message = f.busy + "..." if busy else f.ready
        status = 202 if busy else 200
        if fault == "unavailable":
            message = "Could not load the required information. Try again."
            status = [500, 502, 503, 504][FLOWS.index(f) % 4]
        controls = [
            (
                f.original + "-options" if self.number % 2 else "tools",
                f.neighbor,
                "Different action",
            ),
            ("secondary", f.other, "Other action"),
        ]
        if fault not in {"missing", "unavailable"}:
            label = f.alternate if fault == "lookalike" else f.primary
            controls.insert(
                self.number % 3, (primary_id, label, f.wrong if fault == "incorrect" else f.success)
            )
        buttons = []
        effects = {}
        for ident, label, effect in controls:
            disabled = " disabled" if busy and ident == primary_id else ""
            buttons.append(f'<button id="{ident}"{disabled}>{html.escape(label)}</button>')
            effects[ident] = effect
        return {
            "status": status,
            "markup": f"<h1>{f.domain}</h1><p>{message}</p>"
            + "".join(buttons)
            + '<output id="result"></output>',
            "effects": effects,
            "target": "#" + primary_id,
            "noise": self.number % 3 != 0,
        }


def suite() -> list[Scenario]:
    pairs = [(flow, fault) for flow in FLOWS for fault in KINDS]
    random.Random(76403).shuffle(pairs)
    return [Scenario(flow, fault, i) for i, (flow, fault) in enumerate(pairs, 1)]
