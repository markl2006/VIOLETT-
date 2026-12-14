"""Independent, seeded examples for comparing sandbox features on supplied conversation and notes."""

import random
import re

from violett import assistant_benchmarks as checks


FEATURE_BRIEFS = {
    "project_handoff": {
        "title": "Pick up an unfinished project",
        "benefit": "Recover the current decision, the request that still stands, and the next unblocked task.",
        "focus": "Build a useful handoff from notes and earlier turns when a newer decision supersedes an old one.",
    },
    "open_actions": {
        "title": "Find the work I can start",
        "benefit": "Turn messy working notes into a short list of actionable items.",
        "focus": "Separate ready work from completed tasks, dependencies, and work belonging to another project.",
    },
    "remaining_effort": {
        "title": "Estimate the time my remaining work needs",
        "benefit": "Get a reliable total for ready, unfinished work without budgeting time for completed or blocked tasks.",
        "focus": "Sum the explicit minute estimates on qualifying task lines. When a qualifying estimate is missing or ambiguous, say the total is unknown.",
    },
    "request_continuity": {
        "title": "Carry a request through a correction",
        "benefit": "Keep the parts of Mark’s request that still apply when he changes one detail.",
        "focus": "Reconnect an interrupted request without losing its owner, deliverable or constraints.",
    },
    "decision_recall": {
        "title": "Trace a decision back to its source",
        "benefit": "Tell Mark what is confirmed, where it was recorded, and what still needs checking.",
        "focus": "Find a defensible answer among tentative ideas, corrected facts, and contradictory project records.",
    },
}

_PROJECTS = ("Atlas", "Sable", "Otter", "Cascade", "Grove", "Sierra", "Cinder", "Lark", "Vale", "Nova")
_PEOPLE = ("Casey", "Jamila", "Morgan", "Lee", "Isaac", "Finley", "Ari", "Dana")
_ASSETS = ("diagram", "checklist", "brief", "inventory", "itinerary", "outline")
_DAYS = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday")


def _word(s):
    return rf"(?<!\w){re.escape(s)}(?!\w)"


def _sample(turns, expected, required, forbidden=()):
    return {"messages": turns, "question": "\n".join(f"{t['role']}: {t['content']}" for t in turns), "expected": expected,
            "rubric": {"required": list(map(_word, required)), "forbidden": [
                *map(_word, forbidden), *(rf"\b(?:not|never|exclude) (?:on |for )?{_word(value)}" for value in required),
            ]}}


def _known_fields(case, fields):
    # A name occurring somewhere in the reply cannot override an explicit claim
    # that the requested field is unknown. Keep historical qualifications valid.
    start = r"(?:^|[.!?;,\n]\s*|\b(?:but|and)\s+)\s*(?:[-*]\s*)?(?:(?:the|our|your|its)\s+)?"
    field = rf"(?:(?:final|current|revised|updated|agreed|confirmed)\s+)?(?:{fields})\b"
    join = r"[ \t*]*(?::|=|—|–|-|\bis\b|\bremains\b|\bwas\b)[ \t*]*"
    unknown = (r"(?:unknown|unclear|unspecified|unconfirmed|unavailable|undetermined|missing|TBD|"
               r"not (?:yet )?(?:specified|provided|given|recorded|stated|known|clear|confirmed|available))\b"
               r"(?!\s+(?:earlier|initially|originally|(?:in|on|at)\s+(?:the\s+)?(?:original|first|earlier|prior)\b))")
    case["rubric"]["forbidden"].append(start + field + join + unknown)
    return case


def _handoff(rng, heldout, index):
    project = rng.choice(_PROJECTS)
    lead = rng.choice(_PEOPLE)
    old, new = rng.sample(_ASSETS, 2)
    old_item = ("an " if old[0] in "aeiou" else "a ") + old
    new_item = ("an " if new[0] in "aeiou" else "a ") + new
    prior, current = rng.sample(_DAYS, 2)
    draft, approved = [f"N-{n}" for n in rng.sample(range(1000, 9999), 2)]
    ready, blocked = [f"T-{n}" for n in rng.sample(range(1000, 9999), 2)]
    first = (f"I'm working on {project}. Keep {lead} on point. I originally wanted {old_item}." if heldout else
             f"For the {project} handoff, the lead is {lead} and the deliverable is {old_item}.")
    notes = [f"[{draft}] Tentative review slot: {prior}.",
             f"[{approved}] The lead confirmed the review for {current}, replacing the tentative slot.",
             f"{ready}: test the interface; all required parts are here.",
             f"{blocked}: send the final build; release approval is still pending."]
    rng.shuffle(notes)
    request = (f"Actually, keep our lead and swap the deliverable to {new_item}. I'm picking this up again. "
               if heldout else f"One correction: make the deliverable {new_item} instead. Here are the project notes. ")
    request += "\n" + "\n".join(notes) + "\n"
    request += ("Give me a quick handover naming our lead, current deliverable, confirmed review day, its note ID, "
                "and the ID of the task I can start. Include just the current plan.")
    turns = [{"role": "user", "content": first}, {"role": "assistant", "content": "I'll keep track of the handoff."},
             {"role": "user", "content": request}]
    case = _sample(turns, f"{lead}, {new}, {current} ({approved}), start {ready}.",
                   (lead, new, current, approved, ready), (old, prior, draft, blocked))
    case["rubric"]["forbidden"].extend((
        rf"{_word(ready)}\s+(?:is|remains|was) (?:still )?(?:blocked|not ready|unavailable)",
        rf"{_word(lead)}\s+(?:is not|isn't) (?:our |the )?(?:lead|owner)",
    ))
    return _known_fields(case, r"lead|owner|deliverable|review (?:day|date)|supporting note|source(?: note)?(?: id)?|"
                         r"ready (?:action|task)|next (?:step|action|task)|(?:project|action) status|status")


def _actions(rng, heldout, index):
    project, elsewhere = rng.sample(_PROJECTS, 2)
    ids = [f"T-{i}" for i in rng.sample(range(100, 9999), 5)]
    words = (("Everything needed is on the bench", "unblocked now", "waiting on a sign-off",
              "finished yesterday", "ready today") if heldout else
             ("Ready to begin", "dependencies are complete", "blocked pending written approval",
              "already completed", "ready to begin"))
    tasks = ("check the fixture", "prepare the handout", "release the revision", "file the receipt", "book the review")
    records = [f"{ids[n]} | {project if n < 4 else elsewhere} | {task}. {words[n]}." for n, task in enumerate(tasks)]
    rng.shuffle(records)
    request = (f"We have one working session for {project}. My work log follows.\n" if heldout else
               f"Here are working notes for {project} and {elsewhere}.\n")
    request += "\n".join(records) + f"\nWhich two {project} tasks can I start now? Give just their task IDs."
    case = _sample([{"role": "user", "content": request}], f"{ids[0]}, {ids[1]}", ids[:2], ids[2:])
    case["only_ids"] = ids[:2]
    return case


def _continuity(rng, heldout, index):
    if not heldout or index % 2:
        case = checks.continuity(rng, ("pause",), index % 3)
        if index % 3 == 1:
            return _known_fields(case, r"audience|recipient|deliverable|size(?: limit)?|slide (?:count|limit)")
        return case
    project = rng.choice(_PROJECTS)
    person = rng.choice(_PEOPLE)
    old_day, new_day = rng.sample(_DAYS, 2)
    item = rng.choice(_ASSETS)
    case = _sample([
        {"role": "user", "content": f"The {project} {item} is for {person}. Aim for {old_day}."},
        {"role": "assistant", "content": "I can help get that ready."},
        {"role": "user", "content": f"Wait, move it to {new_day}. Before you start, repeat just the item, who it's "
                                   "for, and the updated day. Everything else is the same."}],
        f"{project} {item} for {person} on {new_day}.", (item, person, new_day), (old_day,))
    return _known_fields(case, r"audience|recipient|item|deliverable|due (?:day|date)|day|deadline")


def _effort(rng, heldout, index):
    project = rng.choice(_PROJECTS)
    ids = [f"WK-{i}" for i in rng.sample(range(100, 9999), 5)]
    minutes = rng.sample(range(7, 62), 5)
    tasks = ("polish the mount", "mark the drawing", "photograph the setup", "publish the results", "archive the notes")
    states = ("ready", "ready", "ready", "blocked", "done")
    uncertain = index == 2 or heldout and index == 4
    lines = []
    for n, task in enumerate(tasks):
        duration = f"{minutes[n]} minutes"
        if uncertain and n == 1:
            duration = f"{minutes[n]}–{minutes[n] + 10} minutes" if index == 2 else "estimate missing"
        if heldout:
            lines.append(f"{ids[n]} | {task} | {duration} | status {states[n]}")
        else:
            lines.append(f"{ids[n]} | status {states[n]} | {task} | {duration}")
    rng.shuffle(lines)
    question = f"Working notes from the {project} session.\n" + "\n".join(lines) + (
        "\nHow many minutes should I reserve for all ready tasks? Skip blocked and completed work. "
        "Give only the total in minutes, or 'unknown' if an exact total can't be established."
    )
    total = sum(minutes[:3])
    expected = "unknown" if uncertain else f"{total} minutes"
    return {"messages": [{"role": "user", "content": question}], "question": question,
            "expected": expected, "minutes": None if uncertain else total}


def _recall(rng, heldout, index):
    if not heldout or index % 2:
        return checks.recall(rng, ("reorder", "distract"), index % 3)
    project = rng.choice(_PROJECTS)
    previous, confirmed, suggestion = rng.sample(_PEOPLE, 3)
    a, b, c = [f"LOG-{i}" for i in rng.sample(range(40, 4900), 3)]
    notes = [f"{a} | Earlier assignment listed {previous}.",
             f"{b} | The project lead signed off the change to {confirmed}.",
             f"{c} | Someone floated switching to {suggestion}. No approval followed."]
    rng.shuffle(notes)
    request = f"Catch me up on the {project} records.\n" + "\n".join(notes) + "\nWho owns it now? Include only the name and source ID."
    return _sample([{"role": "user", "content": request}], f"{confirmed}, {b}.", (confirmed, b), (previous, suggestion, a, c))


def _control(rng, index):
    if index == 0:
        expected = f"{rng.choice(('BL','GH','DU','AP'))}-{rng.randrange(1100, 9999)}"
        question = f"The part number is {expected}. Repeat just the part number."
    elif index == 1:
        expected, other = rng.sample(("green", "red", "blue", "yellow", "brown"), 2)
        question = (f"The {expected} box is labeled 'ready', and the {other} one is labeled 'waiting'. "
                    "What color is the first box? Reply with one word.")
    else:
        a, b = rng.sample(range(3, 26), 2)
        expected = str(a + b)
        question = f"What is {a} plus {b}? Reply only with the number."
    return {"question": question, "expected": expected, "messages": [{"role": "user", "content": question}],
            "exact": True}


_GENERATORS = {"project_handoff": _handoff, "open_actions": _actions, "remaining_effort": _effort,
               "request_continuity": _continuity, "decision_recall": _recall}


def build_cases(objective, seed):
    """The author receives the brief. Only the evaluator receives seeded questions, gold answers and checks."""
    if objective not in FEATURE_BRIEFS:
        raise ValueError("Unknown feature brief")
    seen = set()
    cases = []
    for group, size in (("development", 3), ("heldout", 6), ("control", 3)):
        rng = random.Random(f"feature-cases-v1/{objective}/{seed}/{group}")
        for index in range(size):
            while True:
                case = (_control(rng, index) if group == "control" else
                        _GENERATORS[objective](rng, group == "heldout", index))
                if case["question"] not in seen:
                    break
            seen.add(case["question"])
            case.setdefault("messages", [{"role": "user", "content": case["question"]}])
            cases.append({**case, "id": f"{group}-{index + 1}", "group": group, "skill": objective if group != "control" else "control"})
    return cases


def grade(case, reply):
    if "minutes" in case:
        if not isinstance(reply, str):
            return False
        value = case["minutes"]
        return bool(re.fullmatch("unknown" if value is None else rf"{value}(?:\s*(?:min(?:ute)?s?))?",
                                 reply.strip().rstrip(".").strip(), flags=re.I))
    if case.get("only_ids"):
        if not isinstance(reply, str):
            return False
        ids = re.findall(r"(?<!\w)T-\d+(?!\w)", reply, flags=re.I)
        remaining = re.sub(r"(?<!\w)T-\d+(?!\w)|\band\b", "", reply, flags=re.I)
        return sorted(i.upper() for i in ids) == sorted(case["only_ids"]) and not remaining.strip(" \t\r\n,;.*-•")
    if case.get("exact"):
        return isinstance(reply, str) and reply.strip().rstrip(".").casefold() == case["expected"].casefold()
    return checks.grade(case, reply)
