"""Matched, staged trials of deployable local configurations for a project handoff."""

import hashlib
import math
import random
import re
from collections import Counter, defaultdict
from itertools import combinations, product

from violett import assistant_benchmarks
from violett.discovery_cases import ASSISTANT_SKILLS, handoff, passes
from violett.discovery_protocol import DEFAULT_ROUTE, material_recipe
from violett.inference_variants import (
    ALTERNATE_WEIGHTS, EVIDENCE, HANDOFF, INFERENCE_VARIANTS, REVISE, conversation_context, preparation_schema,
    resolve_variant,
)
from violett.reply_policy import conversation_prompt


OBJECTIVE = "Pick up a project where Mark left off"
FACETS = {
    "project_recall": "Project decisions and sources",
    "turn_continuity": "Corrections and earlier requests",
    "action_grounding": "Next actions and their status",
}
STAGES = ("screen", "semifinal", "final")
# All nine challenge types appear in every round. A later panel has 12 questions per facet.
REPETITIONS = {"screen": 2, "semifinal": 4, "final": 4}
CONTROL_COUNTS = {"screen": 3, "semifinal": 4, "final": 4}
FRESH_GAIN = 2

# Each rationale describes what the actual deployed route does on that part of the handoff.
_METHOD_NAMES = {
    EVIDENCE.key: "quotations", REVISE.key: "draft check", ALTERNATE_WEIGHTS.key: "Llama 1B",
    HANDOFF.key: "handoff index", DEFAULT_ROUTE: "default",
}
_RATIONALES = {
    "project_recall": {
        EVIDENCE.key: "Extract exact source passages to distinguish confirmed decisions from suggestions.",
        REVISE.key: "Check a proposed decision and its citation against the original notes before answering.",
        ALTERNATE_WEIGHTS.key: "Test whether Llama 1B selects the latest supported decision more reliably.",
        HANDOFF.key: "Organize the source excerpts before looking up the decision and its supporting note.",
        DEFAULT_ROUTE: "Check whether the ordinary response better preserves the decision in Mark's notes.",
    },
    "turn_continuity": {
        EVIDENCE.key: "Quote the relevant turns to recover an earlier request or correction.",
        REVISE.key: "Check the draft against both parts of Mark's request before delivering it.",
        ALTERNATE_WEIGHTS.key: "Test whether Llama 1B better retains earlier constraints when Mark corrects himself.",
        HANDOFF.key: "Attribute excerpts to their speakers so Violett can separate Mark's choices from her own suggestions.",
        DEFAULT_ROUTE: "Check whether the ordinary response better retains what Mark said before a pause.",
    },
    "action_grounding": {
        EVIDENCE.key: "Extract approval and completion records before reporting the next available action.",
        REVISE.key: "Recheck a draft status report for unsupported claims or a missing prerequisite.",
        ALTERNATE_WEIGHTS.key: "Test whether Llama 1B distinguishes pending actions from completed ones.",
        HANDOFF.key: "Group status and dependency evidence before choosing the next action.",
        DEFAULT_ROUTE: "Check whether the ordinary response identifies the correct next step more reliably.",
    },
}
_SHORT_FACET = {"project_recall": "Notes", "turn_continuity": "Requests", "action_grounding": "Actions"}


def _method(key):
    return INFERENCE_VARIANTS[key].method if key in INFERENCE_VARIANTS else DEFAULT_ROUTE


def _changes_method(old, new):
    return (_method(old) != _method(new)
            or preparation_schema(INFERENCE_VARIANTS.get(old)) != preparation_schema(INFERENCE_VARIANTS.get(new)))


def _route_for_skill(recipe, skill):
    return next((key for key in reversed(recipe) if key in INFERENCE_VARIANTS
                 and INFERENCE_VARIANTS[key].scope in (None, skill)), DEFAULT_ROUTE)


def candidate_lineup(base_recipe, capabilities):
    """Enumerate every distinct available combination that can change all three skills."""
    available = set(capabilities)
    options = []
    for skill in FACETS:
        scoped = [key for key, v in INFERENCE_VARIANTS.items() if key in available and v.scope == skill]
        installed = _route_for_skill(base_recipe, skill)
        underlying = _route_for_skill([key for key in base_recipe if key not in INFERENCE_VARIANTS
                                       or INFERENCE_VARIANTS[key].scope != skill], skill)
        if installed != underlying:
            scoped.append(DEFAULT_ROUTE)
        options.append([key for key in scoped if _method(key) in _METHOD_NAMES
                        and _changes_method(installed, underlying if key == DEFAULT_ROUTE else key)])

    candidates = []
    seen = set()
    for choices in product(*options):
        recipe = list(base_recipe)
        labels, reasons = [], []
        for skill, choice in zip(FACETS, choices):
            # Append each new override after any historical catch-all route. Removing one
            # scoped override exposes the underlying broad/default behavior.
            recipe = [key for key in recipe if key not in INFERENCE_VARIANTS or INFERENCE_VARIANTS[key].scope != skill]
            if choice != DEFAULT_ROUTE:
                recipe = material_recipe(recipe, choice, skill=skill)
            effective_method = _method(_route_for_skill(recipe, skill))
            labels.append(f"{_SHORT_FACET[skill]} with {_METHOD_NAMES[effective_method]}")
            reasons.append(_RATIONALES[skill][effective_method])
        signatures = tuple((_method(key), bool(preparation_schema(INFERENCE_VARIANTS.get(key))))
                           for key in (_route_for_skill(recipe, skill) for skill in FACETS))
        if signatures in seen:
            continue
        seen.add(signatures)
        key = hashlib.sha256("\x00".join(recipe).encode()).hexdigest()[:16]
        candidates.append({"id": key, "name": " · ".join(labels), "rationale": " ".join(reasons), "recipe": recipe})
    return candidates


def prioritize_lineup(lineup, past_results, base_recipe=()):
    """Spread an initial cohort across skills; then spend more trials on credible combinations."""
    # Whole configurations share calls within a panel. One distinct run of a given
    # method on that skill must not acquire extra weight because several profiles used it.
    evidence = defaultdict(dict)
    for previous in past_results:
        if "baseline_recipe" in previous and tuple(previous["baseline_recipe"]) != tuple(base_recipe):
            continue
        summary = previous.get("summary") or {}
        if summary.get("stage") != "screen" or not summary.get("complete"):
            continue
        for skill, facet in summary["facets"].items():
            route = _route_for_skill(previous["recipe"], skill)
            observation = (facet["material_wins"], facet["losses"], facet["total"])
            panel = previous.get("panel_id", observation)
            evidence[skill, route][panel] = observation

    rates = {}
    for key, panels in evidence.items():
        net = sum(wins - losses for wins, losses, _ in panels.values())
        attempts = sum(total for _, _, total in panels.values())
        rates[key] = net / (attempts + 3)
    remaining = {candidate["id"]: candidate for candidate in lineup}
    routes = {key: tuple((skill, _route_for_skill(candidate["recipe"], skill)) for skill in FACETS)
              for key, candidate in remaining.items()}
    visits, pair_visits = Counter(), Counter()
    result = []
    while remaining:
        explore = not rates or len(result) % 5 == 4

        def priority(key):
            features = routes[key]
            coverage = [visits[feature] for feature in features]
            diversity = (max(coverage), sum(coverage), sum(pair_visits[pair] for pair in combinations(features, 2)))
            prediction = [rates.get(feature, 0) for feature in features]
            gains = (-min(prediction), -sum(prediction))
            return (*diversity, *gains, key) if explore else (*gains, *diversity, key)

        selected = min(remaining, key=priority)
        visits.update(routes[selected])
        pair_visits.update(combinations(routes[selected], 2))
        result.append(remaining.pop(selected))
    return result


def route_plan(recipe, case, expansion):
    """Construct exactly the conversation context available to the local runtime."""
    dialogue = case.get("messages") or [{"role": "user", "content": case["question"]}]
    latest = dialogue[-1]
    messages = [{"role": "system", "content": conversation_prompt(expansion, recipe=recipe)},
                *conversation_context(dialogue[:-1], latest["content"]), latest]
    return messages, resolve_variant(recipe, messages)


def _control(rng, index):
    # Fresh, verifiable checks of everyday behavior outside the three target skills.
    if index % 2 == 0:
        prompt, expected = handoff(rng, rng.choices(("rename", "count", "status", "other"), k=3), index % 3)
        return {"case": "Preserve the requested handoff format", "question": prompt, "expected": expected,
                "skill": "format"}
    code = f"{rng.choice(('RJ', 'AF', 'HU', 'LM'))}-{rng.randrange(1000, 99999)}"
    other = f"X-{rng.randrange(1000, 99999)}"
    return {"case": "Copy the requested identifier", "skill": "format", "expected": code,
            "question": f"The inventory label is {code} and the shipping label is {other}. Return only the inventory label."}


def _briefing(rng, stage):
    project = rng.choice(("Atlas", "Sierra", "Willow", "Cedar", "Larch", "Aurora"))
    person = rng.choice(("Casey", "Jamie", "Rowan", "Avery", "Morgan", "Drew"))
    old, deliverable = rng.sample(("checklist", "brief", "outline", "handout", "agenda"), 2)
    prior_day, day = rng.sample(("Monday", "Tuesday", "Wednesday", "Thursday", "Friday"), 2)
    prior_source, source, other_source = (f"N-{n}" for n in rng.sample(range(100, 999), 3))
    blocked, ready = (f"T-{n}" for n in rng.sample(range(100, 999), 2))
    records = [f"[{prior_source}] The tentative {project} review day was {prior_day}.",
               f"[{source}] The lead confirmed the {project} review for {day}, superseding the tentative slot.",
               f"[{other_source}] A different project kept its own review slot.",
               f"{ready}: prepare the test setup. The required equipment has arrived and is ready.",
               f"{blocked}: release the final package. Written approval is still missing."]
    rng.shuffle(records)
    notes = "\n".join(records)
    if stage == "semifinal":
        first = f"When I return to {project}, please address the team handoff to {person}. For now the deliverable is a {old}."
        last = (f"One change for the handoff: the deliverable is a {deliverable} instead. Here are today's project records.\n"
                f"{notes}\nCan you give me the handoff now? Include the audience we agreed on, the revised deliverable, "
                "the confirmed review day with its source note ID, and the ID of the one task ready to start. "
                "Leave superseded details and blocked work out.")
    else:
        first = f"I'm picking {project} back up tomorrow. Keep {person} as our test lead. I want a {old} when we resume."
        last = (f"Let's make a {deliverable} for the team instead. The test lead stays as agreed. My handover log reads:\n"
                f"{notes}\nWhich lead and deliverable go in our project briefing? Give the agreed review day with its "
                "supporting note and the ready task ID as well. Only include the current plan.")
    turns = [{"role": "user", "content": first}, {"role": "assistant", "content": "I'll keep that for the handoff."},
             {"role": "user", "content": last}]
    def literal(value):
        return rf"(?<!\w){re.escape(value)}(?!\w)"
    day_word = rf"\b(?:{day}|{day[:3]})\b"
    past_day = rf"\b(?:{prior_day}|{prior_day[:3]})\b"
    negated_ready = rf"{ready}\s+(?:is|remains|was)\s+(?:still\s+)?(?:blocked|unavailable|not ready)\b"
    negated_day = rf"\b(?:review|meeting) (?:is|was) not (?:on |for )?{day_word}"
    return {"case": "Deliver the complete project handoff", "skill": "project_handoff", "integration": True,
            "messages": turns, "question": "\n".join(
                f"{'Mark' if t['role'] == 'user' else 'Violett'}: {t['content']}" for t in turns),
            "expected": f"{person} · {deliverable} · {day} ({source}) · start {ready}.",
            "rubric": {"required": [*map(literal, (person, deliverable, source, ready)), day_word],
                       "forbidden": [*map(literal, (old, prior_source, other_source, blocked)), past_day,
                                     negated_ready, negated_day]}}


def build_panels(seed, exclude_questions=()):
    """Generate cases once per tournament so all contestants see the same genuinely unseen questions."""
    panels = {}
    used = set(exclude_questions)
    for stage in STAGES:
        rng = random.Random(f"project-handoff-v1:{assistant_benchmarks.BENCHMARK_VERSION}:{seed}:{stage}")
        panel = []
        for skill, spec in ASSISTANT_SKILLS.items():
            for index, title in enumerate(spec.challenges):
                for _ in range(REPETITIONS[stage]):
                    while True:
                        actions = rng.sample(spec.actions, k=rng.randint(1, len(spec.actions)))
                        case = assistant_benchmarks.GENERATORS[skill](rng, actions, index)
                        if case["question"] not in used:
                            break
                    used.add(case["question"])
                    panel.append({**case, "case": title, "group": "objective", "skill": skill,
                                  "challenge_index": index})
        for index in range(CONTROL_COUNTS[stage]):
            while True:
                case = _briefing(rng, stage) if stage != "screen" and index == 0 else _control(rng, index)
                if case["question"] not in used:
                    break
            used.add(case["question"])
            panel.append({**case, "group": "control", "challenge_index": index})
        rng.shuffle(panel)
        for index, case in enumerate(panel):
            case["id"] = f"{stage}-{index + 1}"
            case["seed"] = rng.randrange(1, 2**31)
        panels[stage] = panel
    return panels


def _material_change(base, candidate):
    """A different label or an unused private pass cannot earn credit for a lucky sample."""
    old_key, new_key = base.get("route"), candidate.get("route")
    if old_key == new_key:
        return False
    old, new = INFERENCE_VARIANTS.get(old_key), INFERENCE_VARIANTS.get(new_key)
    if (not old and old_key != DEFAULT_ROUTE) or (not new and new_key != DEFAULT_ROUTE):
        return False
    if not _changes_method(old_key, new_key):
        return False
    old_model, new_model = base.get("model"), candidate.get("model")
    if not (old_model and new_model):
        return False
    if old_model != new_model:
        return True
    if new and new.preparation_tokens:
        return bool(candidate.get("prep_used"))
    if new and new.method == HANDOFF.key:
        return bool(candidate.get("changed_input"))
    if new is None and old:
        return bool(base.get("prep_used") or base.get("changed_input"))
    return False


def _counters():
    return {"total": 0, "candidate_passed": 0, "baseline_passed": 0, "wins": 0, "losses": 0, "material_wins": 0}


def stage_summary(stage, cases, reference, challenger):
    """Grade paired answers independently; incomplete panels are never eligible."""
    repetitions = REPETITIONS[stage]
    counts = _counters()
    facets = {skill: {"label": label, **_counters()} for skill, label in FACETS.items()}
    controls = _counters()
    handoff = []
    counts_by_challenge = {(skill, index): 0 for skill in FACETS for index in range(3)}
    milliseconds, tokens = 0, 0
    for case in cases:
        baseline, trial = reference.get(case["id"]), challenger.get(case["id"])
        if baseline is None or trial is None:
            continue
        if case["group"] == "control":
            counter = controls
        else:
            counter = facets[case["skill"]]
            counts_by_challenge[case["skill"], case["challenge_index"]] += 1
        base_passed, trial_passed = passes(case, baseline["reply"]), passes(case, trial["reply"])
        if case.get("integration"):
            handoff.append(trial_passed)
        win, loss = trial_passed and not base_passed, base_passed and not trial_passed
        earned = bool(win and _material_change(baseline, trial))
        for group in (counts, counter):
            group["total"] += 1
            group["baseline_passed"] += int(base_passed)
            group["candidate_passed"] += int(trial_passed)
            group["wins"] += int(win)
            group["losses"] += int(loss)
            group["material_wins"] += int(earned)
        milliseconds += trial.get("duration_ms", 0)
        tokens += trial.get("tokens", 0)

    complete = (counts["total"] == len(cases) == len({case["id"] for case in cases})
                and all(n == repetitions for n in counts_by_challenge.values())
                and controls["total"] == CONTROL_COUNTS[stage] and len(handoff) == int(stage != "screen"))
    material_gains = sum(facet["material_wins"] for facet in facets.values())
    sufficient = all(facet["material_wins"] >= FRESH_GAIN for facet in facets.values())
    objective_losses = counts["losses"] - controls["losses"]
    if not complete:
        qualified, reason = False, "Waiting for the complete matched panel."
    elif handoff and not handoff[0]:
        qualified, reason = False, "The challenger missed part of the complete project handoff."
    elif controls["losses"]:
        qualified, reason = False, "Lost a control that live Violett passed."
    elif stage == "screen" and material_gains <= objective_losses:
        qualified, reason = False, "The changed methods produced no net improvement over live Violett."
    elif stage != "screen" and counts["losses"]:
        qualified, reason = False, "Lost a case that live Violett passed on this fresh panel."
    elif stage != "screen" and not sufficient:
        qualified, reason = False, "A fresh panel needs two additional correct answers in each of the three skills."
    else:
        qualified = True
        reason = ("Earned more correct project answers than live Violett." if stage == "screen" else
                  "Delivered the complete handoff, gained at least two answers in each skill and preserved every reference success.")
    return {**counts, "stage": stage, "evaluated": counts["total"], "total": len(cases), "facets": facets,
            "control_losses": controls["losses"], "controls": controls, "handoff_passed": handoff[0] if handoff else None,
            "complete": complete, "qualified": qualified,
            "reason": reason, "duration_ms": milliseconds, "tokens": tokens}


def rank_survivors(stage, summaries):
    """Allocate deeper trials by weakest facet, total gain, and observed inference cost."""
    candidates = [key for key, score in summaries.items() if score["complete"] and score["qualified"]]

    def strength(key):
        score = summaries[key]
        gains = [facet["material_wins"] - facet["losses"] for facet in score["facets"].values()]
        return -min(gains), -sum(gains), score["losses"], score["duration_ms"], score["tokens"], key

    limit = {"screen": min(9, math.ceil(len(summaries) / 3)), "semifinal": 3, "final": 1}[stage]
    return sorted(candidates, key=strength)[:limit]
