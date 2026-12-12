"""Use the same definition of missing metadata for approval and reporting."""

MISSING_LABELS = frozenset({"", "unknown", "none", "unassigned", "null", "n/a", "-"})


def record_label(value):
    if not isinstance(value, str):
        return None
    label = value.strip()
    return None if label.lower() in MISSING_LABELS else label
