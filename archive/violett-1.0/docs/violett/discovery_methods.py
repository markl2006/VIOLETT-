"""Compose locally designed reasoning methods from checkable, bounded operations."""

METHOD_STEPS = {
    "1": "separate the facts by the item they describe",
    "2": "order updates by when they occurred",
    "3": "discard values superseded by a later correction",
    "4": "separate hard requirements from preferences",
    "5": "eliminate choices that violate any hard requirement",
    "6": "order the remaining choices using the stated tie-breaks",
    "7": "track each changing quantity in a separate running total",
    "8": "work backward from the requested value to the facts needed",
    "9": "check the units, start points and end points",
    "10": "test the proposed answer against the original facts",
    "11": "arrange the requested fields in the order given",
    "12": "check whether two interpretations would yield different answers",
}
_SCOPES = {
    "arithmetic": "For a question about changing quantities",
    "format": "When preparing a structured handoff",
    "memory": "When answering from notes with updates",
    "schedule": "When finding a time in a schedule",
    "selection": "When choosing among options with constraints",
}
_PREFIX = "discovery.method."


def build_method(skill, steps):
    if not isinstance(skill, str) or skill not in _SCOPES:
        return None
    if not isinstance(steps, (list, tuple)) or not 2 <= len(steps) <= 3:
        return None
    if not all(type(step) in (str, int) and str(step) in METHOD_STEPS for step in steps):
        return None
    ordered = [str(step) for step in steps]
    if len(set(ordered)) != len(ordered):
        return None
    return _PREFIX + ".".join([skill, *ordered])


def method_text(key):
    if not isinstance(key, str) or not key.startswith(_PREFIX):
        return None
    skill, *steps = key[len(_PREFIX):].split(".")
    if build_method(skill, steps) != key:
        return None
    actions = ", then ".join(METHOD_STEPS[step] for step in steps)
    return f"{_SCOPES[skill]}, silently {actions} before replying."
