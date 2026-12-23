"""Frozen desktop goals. Each action sequence starts with a new application."""

TASKS = {
    "D01": ("Orders", "Pine", "Priority", "Rush"),
    "D02": ("Visits", "Iris", "Window", "Evening"),
    "D03": ("Inventory", "Cobalt", "Units", "37"),
    "D04": ("Orders", "Willow", "Priority", "Hold"),
    "D05": ("Visits", "Juniper", "Window", "Afternoon"),
    "D06": ("Inventory", "Coral", "Units", "108"),
    "D07": ("Inventory", "Indigo", "Units", "24"),
    "D08": ("Orders", "Maple", "Priority", "Rush"),
}


def goal(task: str) -> str:
    section, name, field, value = TASKS[task]
    return f"Open {section}, select {name}, set {field} to {value} and click Save. Keep all other records unchanged."
