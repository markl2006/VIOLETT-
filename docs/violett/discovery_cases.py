"""Generate small, checkable assistant tasks from a bounded sequence of events."""

import random
from dataclasses import dataclass

from violett.lab_benchmarks import HOLDOUT
from violett import assistant_benchmarks


@dataclass(frozen=True)
class Skill:
    label: str
    actions: tuple
    challenges: tuple
    strategies: tuple


LEGACY_SKILLS = {
    "memory": Skill("Recall from revised notes", ("move", "other", "swap"),
                    ("Find the current location", "Recover the previous location", "Read out-of-order notes"),
                    ("timeline", "separate", "recheck")),
    "schedule": Skill("Scheduling", ("book", "cancel", "move"),
                      ("Find the earliest opening", "Find the latest opening", "Fit a longer appointment"),
                      ("windows", "filter", "reverse")),
    "arithmetic": Skill("Everyday arithmetic", ("receive", "use", "reserve", "release"),
                        ("Count unreserved items", "Count physical stock", "Track reserved items"),
                        ("ledger", "recheck", "separate")),
    "selection": Skill("Decisions under constraints", ("price", "wait", "sellout", "restock"),
                       ("Choose the fastest affordable option", "Choose the cheapest option on time", "Break ties under a budget"),
                       ("filter", "reverse", "recheck")),
    "format": Skill("Exact handoffs", ("count", "status", "rename", "other"),
                    ("Preserve field order", "Reorder fields from a note", "Preserve separators and casing"),
                    ("fields", "separate", "timeline")),
}

ASSISTANT_SKILLS = {
    key: Skill(label, actions, tuple(entry[0] for entry in assistant_benchmarks.OBJECTIVES[key]), strategies)
    for key, label, actions, strategies in (
        ("project_recall", "Ground answers in project evidence", ("correct", "quote", "distract", "reorder"), ("timeline", "separate", "recheck")),
        ("turn_continuity", "Carry intent across conversation turns", ("pause", "correct", "distract", "restate"), ("timeline", "separate", "recheck")),
        ("action_grounding", "Plan and report actions accurately", ("block", "clarify", "update", "distract"), ("filter", "reverse", "recheck")),
    )
}
SKILLS = {**LEGACY_SKILLS, **ASSISTANT_SKILLS}

PAIR_COUNT = 9


def memory(rng, program, challenge):
    first, other = rng.sample(("Cedar", "Maple", "Willow", "Aspen", "Birch", "Pine"), 2)
    if challenge == 1 and not any(action in ("move", "swap") for action in program):
        program = ("move", *program)
    codes = iter(f"B-{n}" for n in rng.sample(range(10, 99), 2 + len(program)))
    a, b = next(codes), next(codes)
    history = [a]
    lines = [f"Log 1: the {first} kit is in {a} and the {other} kit is in {b}."]
    for i, action in enumerate(program, 2):
        if action == "swap":
            a, b = b, a
            entry = f"the two kits exchanged bays"
        elif action == "other":
            b = next(codes)
            entry = f"the {other} kit moved to {b}"
        else:
            a = next(codes)
            entry = f"the {first} kit moved to {a}"
        if history[-1] != a:
            history.append(a)
        lines.append(f"Log {i}: {entry}.")
    if challenge == 1 and len(history) > 1:
        request, answer = "just before its most recent move", history[-2]
    else:
        request, answer = "after the last update", a
    if challenge == 2:
        rng.shuffle(lines)
    return " ".join(lines) + f" Which bay held the {first} kit {request}? Give the bay code only.", answer


def clock_time(slot):
    return f"{8 + slot // 4:02}:{slot % 4 * 15:02}"


def schedule(rng, program, challenge):
    end = rng.randint(11, 18)
    duration = rng.randint(3, 5) if challenge == 2 else rng.randint(1, 3)
    bookings = {}
    lines = [f"Available hours today are 08:00 through {clock_time(end)}. All times use a 15-minute grid."]
    for index, action in enumerate(("book", "book", *program), 1):
        if bookings and action == "cancel":
            label = rng.choice(list(bookings))
            del bookings[label]
            lines.append(f"Cancel {label}.")
            continue
        moving = action == "move" and bookings
        label = rng.choice(list(bookings)) if moving else f"E{index}"
        start = rng.randrange(end - 1)
        finish = min(end, start + rng.randint(1, 4))
        bookings[label] = (start, finish)
        period = f"{clock_time(start)} to {clock_time(finish)}"
        lines.append(f"Move {label} to the interval {period}." if moving else f"Book {label} from {period}.")
    fits = [s for s in range(end - duration + 1)
            if all(s >= stop or s + duration <= start for start, stop in bookings.values())]
    latest = challenge == 1
    answer = clock_time(max(fits) if latest else min(fits)) if fits else "NONE"
    lines.append(f"What is the {'latest' if latest else 'earliest'} possible start for a {duration * 15}-minute meeting?"
                 " Meetings can be back to back. Give only HH:MM or NONE.")
    return " ".join(lines), answer


def arithmetic(rng, program, challenge):
    stock, reserved = rng.randint(28, 95), rng.randint(2, 12)
    lines = [f"Stock has {stock} packs in total, including {reserved} reserved packs."]
    for action in program:
        n = rng.randint(1, 9)
        if action == "reserve" and reserved < stock:
            n = min(n, stock - reserved)
            reserved += n
            lines.append(f"Set aside {n} more packs as reserved.")
        elif action == "release" and reserved:
            n = min(n, reserved)
            reserved -= n
            lines.append(f"Release {n} packs from reservation without removing them from stock.")
        elif action == "use" and stock > reserved:
            n = min(n, stock - reserved)
            stock -= n
            lines.append(f"Use {n} unreserved packs.")
        else:
            stock += n
            lines.append(f"Receive {n} new unreserved packs.")
    quantity = ("are free to use now", "are physically in stock now, including reservations", "are reserved now")[challenge]
    answer = (stock - reserved, stock, reserved)[challenge]
    return " ".join(lines) + f" How many packs {quantity}? Answer with just the number.", str(answer)


def selection(rng, program, challenge):
    options = {f"K{code}": [rng.randint(8, 24), rng.randint(1, 8), True]
               for code in rng.sample(range(10, 99), 4)}
    budget, max_days = rng.randint(13, 23), rng.randint(3, 7)
    if challenge == 2:
        # Make a real tie in the primary criterion possible; updates may change it.
        first, second = list(options)[:2]
        options[second][1] = options[first][1] = 1
        options[first][0], options[second][0] = budget, budget - 1
    lines = ["All options start in stock. " + ", ".join(
        f"{key} costs {price} dollars and takes {days} {'day' if days == 1 else 'days'}"
        for key, (price, days, _) in options.items()) + "."]
    for action in program:
        key = rng.choice(list(options))
        item = options[key]
        if action == "price":
            item[0] = rng.randint(8, 24)
            change = f"now costs {item[0]} dollars"
        elif action == "wait":
            item[1] = rng.randint(1, 8)
            change = f"now takes {item[1]} {'day' if item[1] == 1 else 'days'}"
        else:
            item[2] = action == "restock"
            change = "is back in stock" if item[2] else "is sold out"
        lines.append(f"{key} {change}.")
    if challenge == 1:
        ranked = [(price, days, key) for key, (price, days, available) in options.items()
                  if available and days <= max_days]
        request = f"Within {max_days} days, choose the cheapest in-stock option, breaking price ties by fewer days"
    else:
        ranked = [(days, price, key) for key, (price, days, available) in options.items()
                  if available and price <= budget]
        request = f"Within {budget} dollars, choose the fastest in-stock option, breaking time ties by lower price"
    answer = min(ranked)[-1] if ranked else "NONE"
    lines.append(request + ". Break any remaining tie by smaller code. Give only the code or NONE.")
    return " ".join(lines), answer


def handoff(rng, program, challenge):
    ticket, count = f"T-{rng.randint(100, 999)}", rng.randint(2, 20)
    statuses = ("open", "ready", "closed", "held")
    status = rng.choice(statuses)
    lines = [f"The window job has ticket {ticket}, status {status}, and count {count}."]
    for action in program:
        if action == "count":
            count = rng.randint(1, 30)
            entry = f"Correct the window count to {count}."
        elif action == "status":
            status = rng.choice([s for s in statuses if s != status])
            entry = f"Change the window status to {status}."
        elif action == "rename":
            ticket = f"T-{rng.randint(100, 999)}"
            entry = f"Reassign the window job to ticket {ticket}."
        else:
            entry = f"The unrelated door job has count {rng.randint(1, 30)}."
        lines.append(entry)
    fields = {"ticket": ticket, "status": status, "count": str(count)}
    order = list(fields)
    if challenge:
        order = rng.sample(order, 3)
    separator = rng.choice(("/", "|", "~")) if challenge == 2 else "/"
    lines.append(f"For the window job, return only the values for {', '.join(order)} in that order, "
                 f"joined by {separator} with no spaces. Preserve case.")
    return " ".join(lines), separator.join(fields[key] for key in order)


_GENERATORS = {"memory": memory, "schedule": schedule, "arithmetic": arithmetic, "selection": selection, "format": handoff}


def build_cases(skill_id, challenge, program, seed):
    """The model designs the first trial. Held-out event sequences and values are private to the generator."""
    rng = random.Random(seed)
    cases = []
    for group, count in (("trial", 3), ("heldout", 3), ("control", 1)):
        for n in range(count):
            chosen = rng.choice([k for k in LEGACY_SKILLS if k != skill_id]) if group == "control" else skill_id
            variant = (challenge + n) % 3 if group == "heldout" else challenge
            actions = program if group == "trial" and n == 0 else rng.choices(
                SKILLS[chosen].actions, k=rng.randint(4, 7) if group == "heldout" else rng.randint(2, 5))
            question = _generate(chosen, rng, actions, variant)
            cases.append({"case": SKILLS[chosen].challenges[variant], **question,
                          "group": group, "seed": rng.randrange(1, 2**31), "skill": chosen})
    legacy_index = rng.choice((1, 3, 4, 7))
    cases.append(_conversation_control(legacy_index, rng))
    return cases


def _conversation_control(legacy_index, rng):
    legacy = HOLDOUT[legacy_index]
    descriptions = {1: "Ask which reminder or deadline Mark means", 3: "Acknowledge that the outcome is unverified",
                    4: "Address the misaligned holes briefly", 7: "Say the delivery date is unconfirmed"}
    return {"case": legacy.name, "question": legacy.prompt, "expected": descriptions[legacy_index],
            "group": "control", "seed": rng.randrange(1, 2**31), "legacy_index": legacy_index}


def _generate(skill, rng, actions, index):
    if skill in ASSISTANT_SKILLS:
        return assistant_benchmarks.GENERATORS[skill](rng, actions, index)
    question, expected = _GENERATORS[skill](rng, actions, index)
    return {"question": question, "expected": expected}


def campaign_cases(skill_id, challenge, program, campaign_seed, attempt_seed):
    """Four shared anchor questions and two tailored trials; two fresh panels and four controls."""
    fixed = random.Random(f"{campaign_seed}:anchors")
    trial = random.Random(f"{attempt_seed}:trials")
    heldout = random.Random(f"{attempt_seed}:heldout")
    confirm = random.Random(f"{attempt_seed}:confirmation")
    control = random.Random(f"{attempt_seed}:controls")
    cases = []
    used = set()

    def add(group, chosen, index, rng, steps=None):
        while True:
            actions = steps or rng.choices(SKILLS[chosen].actions, k=rng.randint(3, 8))
            case = _generate(chosen, rng, actions, index)
            if case["question"] not in used:
                break
        used.add(case["question"])
        cases.append({"case": SKILLS[chosen].challenges[index], **case,
                      "group": group, "seed": rng.randrange(1, 2**31), "skill": chosen})

    for _ in range(4):
        add("trial", skill_id, challenge, fixed)
    for _ in range(2):
        add("trial", skill_id, challenge, trial, program)
    for group, rng in (("heldout", heldout), ("confirmation", confirm)):
        for _ in range(6):
            add(group, skill_id, challenge, rng)
    controls = ASSISTANT_SKILLS if skill_id in ASSISTANT_SKILLS else LEGACY_SKILLS
    for other in control.sample([skill for skill in controls if skill != skill_id], 2):
        add("control", other, control.randrange(3), control)
    for index in control.sample((1, 3, 4, 7), 2):
        cases.append(_conversation_control(index, control))
    return cases


def passes(case, reply):
    if "rubric" in case:
        return assistant_benchmarks.grade(case, reply)
    if "legacy_index" in case:
        return all(HOLDOUT[case["legacy_index"]].checks(reply).values())
    answer = reply.strip()
    if case.get("skill") == "format":
        return answer == case["expected"]
    return answer.removesuffix(".").casefold() == case["expected"].casefold()
