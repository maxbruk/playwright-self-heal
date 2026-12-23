"""Matched synthetic inputs for the resource study, independent of the menu rotations."""

import json
from itertools import product

POLICIES = ("rules", "eager", "lazy")
WORKLOADS = ("literal", "repeat", "varied")
REPEATS = 3

FIELDS = (
    ("Mailroom", "Postage", "4", "6"),
    ("Finance", "Currency", "USD", "EUR"),
    ("Camera", "Resolution", "720", "1080"),
    ("Tailoring", "Fabric", "Wool", "Linen"),
)


def workload(name: str) -> bytes:
    if name not in WORKLOADS:
        raise ValueError("Unknown workload")
    sections = {f if name == "literal" else label: f for label, f, _, _ in FIELDS}
    records = {f"ITEM-{i}": {f: old for _, f, old, _ in FIELDS} for i in range(1, 5)}
    edits = []
    for i, key in enumerate(records):
        _, field, before, after = FIELDS[i] if name == "varied" else FIELDS[-1]
        edits.append({"record": key, "field": field, "before": before, "after": after})
    return json.dumps({"sections": sections, "records": records, "edits": edits}).encode()


def schedule() -> list[tuple[int, str, str]]:
    order = []
    for repeat, group in product(range(REPEATS), range(len(WORKLOADS))):
        name = WORKLOADS[(repeat + group) % len(WORKLOADS)]
        offset = (repeat + WORKLOADS.index(name)) % len(POLICIES)
        for mode in POLICIES[offset:] + POLICIES[:offset]:
            order.append((repeat, name, mode))
    return order
