"""Breed local policy clones and test their hypotheses on freshly generated tasks."""

import json
import random
from collections import Counter
from itertools import permutations

from violett.discovery_cases import ASSISTANT_SKILLS, PAIR_COUNT, SKILLS, build_cases, campaign_cases, passes
from violett.discovery_protocol import (
    DEFAULT_ROUTE, finish_runtime, material_recipe, material_trials, route_description, run_runtime, setup_runtime,
)
from violett.discovery_examples import example_strategy
from violett.discovery_methods import METHOD_STEPS, build_method, method_text
from violett.discovery_rules import DISCOVERY_RULES
from violett.inference_variants import INFERENCE_VARIANTS
from violett.reply_policy import conversation_prompt


def skill_choices(cycle, rng):
    recent = cycle.get("recent", [])
    visits = Counter(item.get("skill") for item in recent)
    skills = list(SKILLS)
    rng.shuffle(skills)
    skills.sort(key=lambda skill: visits[skill])
    least = visits[skills[0]]
    choices = [skill for skill in skills if visits[skill] == least][:2]
    if cycle["sequence"] % 3 == 1:
        # Periodically revisit observed weaknesses while reserving other cycles for coverage.
        targets = [signal.get("skill") for signal in cycle.get("signals", [])]
        targets.extend(item.get("skill") for item in recent if item.get("misses"))
        prior = recent[0].get("skill") if recent else None
        target = next((skill for skill in targets if skill in SKILLS and skill != prior), None)
        if target and target not in choices:
            choices = [target, choices[0]]
    return choices


def added_strategy(original, base, rule):
    result = list(original)
    inherited = [key for key in result if key.startswith("discovery.") and key not in base]
    if len(inherited) >= 2:
        result.remove(inherited[0])
    result.append(rule)
    return result


def mutations(skill_id, base, parent):
    original = list(parent["recipe"] if parent else base)
    choices = {}
    for strategy in SKILLS[skill_id].strategies:
        rule = "discovery." + strategy
        result = original.copy()
        if rule in result:
            result.remove(rule)
            change = "Remove"
        else:
            result = added_strategy(original, base, rule)
            change = "Try"
        if set(result) != set(base):
            choices[strategy] = (result, f"{change} this guidance: {DISCOVERY_RULES[rule]}")
    return choices


def _clean_text(value, maximum):
    return " ".join(value.split())[:maximum] if isinstance(value, str) else ""


_FOCUS_STEPS = {
    "memory": (1, 2, 3, 8, 10, 12), "schedule": (2, 4, 5, 8, 9, 10),
    "arithmetic": (1, 3, 7, 8, 9, 10), "selection": (1, 4, 5, 6, 8, 10),
    "format": (1, 2, 3, 7, 10, 11),
}


def _interventions(campaign, base, origin, tried, rng):
    skill, index = campaign["skill"], campaign["challenge_index"]
    original = origin["recipe"] if origin else base
    cards = mutations(skill, base, origin)
    choices = {key: item for key, item in cards.items() if tuple(sorted(item[0])) not in tried}

    steps = _FOCUS_STEPS[skill]
    programs = [*permutations(steps, 2), *permutations(steps, 3)]
    rng.shuffle(programs)
    for program in programs:
        rule = build_method(skill, program)
        recipe = added_strategy(original, base, rule)
        if rule in original or tuple(sorted(recipe)) in tried:
            continue
        choices["steps_" + "_".join(map(str, program))] = (recipe, method_text(rule))
        if len(choices) >= len(cards) + 3:
            break

    # Try instruction changes and demonstrations as different interventions. A
    # changed number in an otherwise identical demo is a poor next experiment.
    attempt = 1 + campaign["attempts"]
    for example_seed in (campaign["id"], campaign["id"] + 1):
        key, description = example_strategy(skill, index, example_seed)
        example = added_strategy(original, base, key)
        if any(rule.startswith("discovery.example.") for rule in original) or tuple(sorted(example)) in tried:
            continue
        if attempt % 4 == 2 or not choices:
            return {"example": (example, description)}
        choices["example"] = (example, description)
        break
    return choices


def campaign_mutations(campaign, base, parent, rng):
    reference = parent["recipe"] if parent else base
    tried = {tuple(sorted(recipe)) for recipe in campaign["tried_recipes"]}
    tried.update((tuple(sorted(base)), tuple(sorted(reference))))
    historical = [campaign.get("best"), *campaign.get("mentors", []), *campaign.get("recent_attempts", [])]
    donors = {}
    for item in historical:
        if (item and item.get("id") and item.get("recipe") and item["recipe"] not in (base, reference)
                and item.get("status") not in ("rejected", "withdrawn", "superseded")):
            donors[item["id"]] = item

    def strength(item):
        return (-item.get("losses", 0) - item.get("parent_losses", 0),
                item.get("heldout_wins", 0) + item.get("confirmation_wins", 0), item.get("wins", 0))

    ranked = sorted(donors.values(), key=strength, reverse=True)
    # Give promising partial results another mutation while keeping the scored
    # reference fixed. A zero-gain recipe can seed recombination after the
    # direct interventions run out. Its original test still counts as a tie.
    primary_wins = ("trial_wins", "heldout_wins", "confirmation_wins")
    promising = next((item for item in ranked if any(item.get(key, 0) for key in primary_wins)), None)
    origins = [parent, *ranked]
    if campaign["attempts"] % 3 == 2 and promising:
        origins = [promising, parent, *(item for item in ranked if item["id"] != promising["id"])]
    for origin in origins:
        choices = _interventions(campaign, base, origin, tried, rng)
        if choices:
            return choices, tried, False, origin if origin is not parent else None

    # No untested recombination is available from these recorded designs.
    # Replication on new observations is explicitly labeled in the record.
    repeat = ranked[0]["recipe"] if ranked else next(iter(mutations(campaign["skill"], base, parent).values()))[0]
    return {"replicate": (repeat, "Retest this existing strategy on independent cases.")}, tried, True, None


def planner_schema(options, challenge_index=None, material=False):
    alternatives = []
    for skill, strategies in options.items():
        fields = {
            "skill": {"enum": [skill]},
            "challenge": {"enum": [challenge_index] if challenge_index else [1, 2, 3]},
            "strategy": {"enum": list(strategies)},
            "program": {"type": "array", "items": {"enum": list(SKILLS[skill].actions)}, "minItems": 2, "maxItems": 6},
            "name": {"type": "string", "minLength": 1, "maxLength": 64},
            "hypothesis": {"type": "string", "minLength": 1, "maxLength": 160},
            "method_steps": {"type": "array", "items": {"enum": [int(key) for key in METHOD_STEPS]},
                             "minItems": 2, "maxItems": 3},
        }
        if material:
            del fields["method_steps"]
        alternatives.append({"type": "object", "properties": fields, "additionalProperties": False,
                             "required": [key for key in fields if key != "method_steps"]})
    return {"oneOf": alternatives}


async def design(local, spec, cycle, infer):
    seed = f"discovery-v1:{spec['revision']}:{cycle['id']}:{cycle['sequence']}"
    rng = random.Random(seed)
    parent = cycle.get("parent")
    campaign = cycle.get("campaign")
    pinned = campaign["challenge_index"] if campaign else None
    material = campaign is not None and campaign["skill"] in ASSISTANT_SKILLS
    parent_recipe = list(parent["recipe"]) if parent and parent["recipe"] != spec["recipe"] else None
    tried, replicate, design_parent = set(), False, None
    if material:
        focus_skill = campaign["skill"]
        capabilities = campaign["capabilities"]
        allocation_capabilities = capabilities
        planned_key = campaign.get("planned_key")
        planned_route = INFERENCE_VARIANTS.get(planned_key)
        existing_scopes = {INFERENCE_VARIANTS[key].scope for key in spec["recipe"] if key in INFERENCE_VARIANTS}
        if (planned_route and planned_route.scope is None) or (planned_key == DEFAULT_ROUTE and existing_scopes == {None}):
            # A lease can predate scoped routing even if the planner did not complete before restart.
            allocation_capabilities = [key for key in capabilities
                                       if key in INFERENCE_VARIANTS and INFERENCE_VARIANTS[key].scope is None]
        available = material_trials(allocation_capabilities, campaign.get("material_attempts", []), spec["recipe"], parent_recipe,
                                    skill=focus_skill)
        if not available:
            raise ValueError("A campaign with no eligible trials must be parked before leasing compute.")
        key = planned_key if planned_key in available else available[0]
        label, description = route_description(key, base_recipe=spec["recipe"], skill=focus_skill)
        choices = [focus_skill]
        options = {focus_skill: {key: (material_recipe(spec["recipe"], key, skill=focus_skill), description)}}
    elif campaign:
        focused = campaign["skill"]
        menu_options, tried, replicate, design_parent = campaign_mutations(campaign, spec["recipe"], parent, rng)
        choices, options = [focused], {focused: menu_options}
    else:
        choices = skill_choices(cycle, rng)
        options = {skill: mutations(skill, spec["recipe"], parent) for skill in choices}
    menu = {
        skill: {"challenges": {i: name for i, name in enumerate(SKILLS[skill].challenges, 1) if not pinned or i == pinned},
                "operations": SKILLS[skill].actions,
                "strategies": {key: value[1] for key, value in options[skill].items()}}
        for skill in choices
    }
    recent = campaign.get("recent_attempts", []) if campaign else cycle.get("recent", [])
    history = [{"skill": item.get("skill"), "strategy": item.get("strategy"), "hypothesis": item.get("hypothesis"),
                "misses": (item.get("misses") or [])[:2], "outcome": item.get("objective_summary")}
               for item in recent[:5]]
    ancestry = ""
    if design_parent:
        ancestry = (f"Inspiration: {design_parent['name']}; its strategy was {json.dumps(design_parent['recipe'])}. "
                    f"Observed result: {design_parent.get('objective_summary', '')}. Improve one part of that approach.\n")
    prompt = (
        "Design a local experiment to improve Violett's replies. Use prior misses to predict a specific improvement. "
        "Pick a skill, one challenge number and a strategy from its menu. Invent a 2–6 operation sequence that could "
        "expose a mistake on that challenge. Copy bare operation IDs exactly. Give a short name (3–6 words) "
        "and a one-sentence prediction of the change. The lab will generate values and check the prediction.\n"
        f"Parent for scoring: {parent['name'] if parent else 'Live Violett'}.\n{ancestry}Recent comparisons: {json.dumps(history)}\n"
        f"Observed skill signals: {json.dumps(cycle.get('signals', []))}\nMenu: {json.dumps(menu)}\n"
    )
    if material:
        prompt += ("The menu specifies the actual inference mechanism under test. Predict a concrete effect "
                   "from that mechanism. Return JSON with skill, challenge, strategy, program, name, and hypothesis.")
    else:
        prompt += ("You can also design a new reasoning method instead of the strategy card: choose 2 or 3 different mental "
                   f"operations in order from {json.dumps(METHOD_STEPS)} and put their integer IDs in method_steps. "
                   "Return JSON with skill, challenge, strategy, program, name, hypothesis and optional method_steps.")
    raw = await infer("designing a new experiment", "You design controlled tests of a local personal assistant. "
                      "Output JSON only.", prompt, max_tokens=250, seed=rng.randrange(1, 2**31),
                      role="planner", response_schema=planner_schema(options, pinned, material),
                      **({"measurements": True} if material else {}))
    if material:
        planner_metrics = {k: raw[k] for k in ("model", "tokens", "duration_ms")}
        raw = raw["reply"]
    method = None
    try:
        plan = json.loads(raw[raw.index("{"):raw.rindex("}") + 1])
        skill_id, strategy = plan["skill"], plan["strategy"]
        if skill_id not in choices or strategy not in options[skill_id]:
            raise ValueError("unavailable skill or strategy")
        index, program = plan["challenge"], plan["program"]
        if type(index) is not int or index not in (1, 2, 3) or (pinned and index != pinned):
            raise ValueError("invalid challenge")
        if not isinstance(program, list) or not 2 <= len(program) <= 6 or any(
            op not in SKILLS[skill_id].actions for op in program
        ):
            raise ValueError("invalid event program")
        name = _clean_text(plan["name"], 72)
        hypothesis = _clean_text(plan["hypothesis"], 240)
        if not (name and hypothesis):
            raise ValueError("empty name or prediction")
        source = "model"
        if not material:
            method = build_method(skill_id, plan.get("method_steps"))
    except (IndexError, KeyError, TypeError, ValueError):
        # Malformed planner output should not starve the GPU or become a production instruction.
        skill_id = choices[0]
        strategy = rng.choice(list(options[skill_id]))
        index = pinned or rng.randint(1, 3)
        program = rng.choices(SKILLS[skill_id].actions, k=rng.randint(3, 6))
        name = SKILLS[skill_id].challenges[index - 1]
        change = label if material else strategy + " guidance"
        hypothesis = f"Test whether {change} improves {SKILLS[skill_id].label.lower()}."
        source = "fallback"
    skill = SKILLS[skill_id]
    recipe = options[skill_id][strategy][0]
    origin = design_parent or parent
    original = origin["recipe"] if origin else spec["recipe"]
    if method and method not in original and strategy not in ("example", "replicate"):
        evolved = added_strategy(original, spec["recipe"], method)
        if set(evolved) != set(spec["recipe"]) and tuple(sorted(evolved)) not in tried:
            recipe, strategy = evolved, method
    if replicate:
        name = "Replicate a previous strategy"
        hypothesis = "Check whether this previously tested approach holds up on fresh samples."
        source = "replication"
    cases = (campaign_cases(skill_id, index - 1, program, f"{campaign['id']}:{skill_id}:{index}", seed)
             if campaign else build_cases(skill_id, index - 1, program, seed))
    count = len(cases) if campaign else PAIR_COUNT
    state = {
        "protocol_version": 4 if material else 3 if campaign else 2, "parent_recipe": parent_recipe,
        **({"campaign_id": campaign["id"], "attempt": 1 + campaign["attempts"]} if campaign else {}),
        "name": name, "skill": skill_id, "skill_label": skill.label, "hypothesis": hypothesis,
        "challenge": skill.challenges[index - 1], "objective": skill.challenges[index - 1],
        "program": program, "source": source, "planner_reply": raw[:1600], "strategy": strategy,
        "recipe": recipe, "parent_name": parent["name"] if parent else "Live Violett",
        "design_parent_id": design_parent["id"] if design_parent else None,
        "design_parent_name": design_parent["name"] if design_parent else None,
        "parent_id": parent["id"] if parent else None, "pair_count": count, "current_group": "trial",
        "total": 1 + (3 if parent_recipe is not None else 2) * count, "done": 1, "cases": cases, "replies": [],
        "confirmation_seed": rng.randrange(1, 2**31), "current_case": cases[0]["case"], "current_side": "baseline",
    }
    if material:
        state.update(material_key=key, planner_compute=planner_metrics)
        setup_runtime(state, local, spec["recipe"], campaign.get("material_attempts", []), capabilities)
    return state


def _pair(case, replies):
    baseline, candidate, *parent = replies
    row = {**case, "baseline": baseline, "candidate": candidate,
           "baseline_passed": passes(case, baseline), "candidate_passed": passes(case, candidate)}
    if parent:
        row.update(parent_answer=parent[0], parent_passed=passes(case, parent[0]))
    return row


def _has_parent_arm(state):
    # Checkpoints written before parent comparisons contain two calls per case, including for child clones.
    return state.get("protocol_version", 1) >= 2 and state.get("parent_recipe") is not None


def _evaluated_pairs(state):
    width = 3 if _has_parent_arm(state) else 2
    replies = state["replies"]
    return [_pair(case, replies[i * width:(i + 1) * width]) for i, case in enumerate(state["cases"])]


def _gain(pair):
    return pair["candidate_passed"] and not pair["baseline_passed"]


def _confirmation(state):
    rows = _evaluated_pairs(state)
    gained = [i for i, row in enumerate(rows) if row["group"] in ("trial", "heldout") and _gain(row)]
    # Prefer a case where the child also surpassed its parent so confirmation can check both comparisons.
    index = next((i for i in gained if not rows[i].get("parent_passed")), gained[0] if gained else 0)
    case = state["cases"][index]
    seed = state["confirmation_seed"]
    if seed == case["seed"]:
        seed = (seed % (2**31 - 1)) + 1
    return {**case, "group": "confirmation", "seed": seed}


def _panel_scores(rows, compared):
    scores = {}
    for group in ("trial", "heldout", "confirmation", "control"):
        panel = [row for row in rows if row["group"] == group]
        scores[group] = {
            "cases": len(panel), "baseline": sum(row["baseline_passed"] for row in panel),
            "candidate": sum(row["candidate_passed"] for row in panel),
            "parent": sum(row["parent_passed"] for row in panel) if compared else None,
            "wins": sum(_gain(row) for row in panel),
            "losses": sum(row["baseline_passed"] and not row["candidate_passed"] for row in panel),
            "parent_wins": sum(compared and row["candidate_passed"] and not row["parent_passed"] for row in panel),
            "parent_losses": sum(compared and row["parent_passed"] and not row["candidate_passed"] for row in panel),
        }
    return scores


def summarize(state):
    rows = _evaluated_pairs(state)
    wins = Counter(row["group"] for row in rows if _gain(row))
    losses = [row for row in rows if row["baseline_passed"] and not row["candidate_passed"]]
    focused = state.get("protocol_version", 1) >= 3
    survives = not losses and bool(wins["trial"] or wins["heldout"] or (focused and wins["confirmation"]))
    compared = _has_parent_arm(state)
    parent_wins = Counter(row["group"] for row in rows
                          if compared and not row["parent_passed"] and row["candidate_passed"])
    parent_losses = sum(compared and row["parent_passed"] and not row["candidate_passed"] for row in rows)
    if compared:
        survives = survives and not parent_losses and bool(
            parent_wins["trial"] or parent_wins["heldout"] or (focused and parent_wins["confirmation"])
        )
    proposal = bool(survives and wins["trial"] and wins["heldout"] and wins["confirmation"])
    panel_scores = _panel_scores(rows, compared)
    if focused:
        proposal = survives and all(
            panel_scores[group]["wins"] and (not compared or panel_scores[group]["parent_wins"])
            for group in ("heldout", "confirmation")
        )
    baseline = sum(row["baseline_passed"] for row in rows)
    candidate = sum(row["candidate_passed"] for row in rows)
    misses = []
    for row in rows:
        if focused:
            if row["group"] == "trial" and not row["candidate_passed"]:
                misses.append(f"{row['case']}: expected {row['expected']}, challenger answered "
                              f"{_clean_text(row['candidate'], 70)!r}.")
        elif row["group"] in ("trial", "heldout") and not row["baseline_passed"]:
            misses.append(f"{row['case']}: expected {row['expected']}, live Violett answered "
                          f"{_clean_text(row['baseline'], 85)!r}.")
        if len(misses) == 3:
            break
    summary = (f"Live Violett passed {baseline}/{len(rows)} and the clone passed {candidate}/{len(rows)}. "
               f"{wins['heldout']} held-out gains, {len(losses)} regressions.")
    if focused:
        summary += f" {wins['confirmation']} gains on fresh confirmation cases."
    elif wins["confirmation"]:
        summary += (" A gain repeated with a different seed." if wins["trial"] or wins["heldout"]
                    else " The clone first improved on the independent-seed replay.")
    if compared:
        summary += f" Against its parent the clone improved {sum(parent_wins.values())} and regressed {parent_losses}."
    excluded = {"cases", "replies", "current_case", "current_side", "current_group", "current_stage", "confirmation_seed",
                "planner_reply", "preparation", "preparation_cost", "answer_execution", "capabilities", "material_history"}
    return {**{k: v for k, v in state.items() if k not in excluded}, "paired_results": rows, "misses": misses,
            "panel_scores": panel_scores, "campaign_win": bool(focused and proposal),
            "wins": sum(wins.values()), "losses": len(losses), "trial_wins": wins["trial"], "heldout_wins": wins["heldout"],
            "confirmation_wins": wins["confirmation"], "control_losses": sum(row["group"] == "control" for row in losses),
            "parent_compared": compared, "parent_losses": parent_losses, "parent_wins": sum(parent_wins.values()),
            "parent_passed": sum(row["parent_passed"] for row in rows) if compared else None,
            "baseline_passed": baseline, "candidate_passed": candidate, "survives": survives, "proposal": proposal,
            "objective_summary": summary}


async def run_discovery(local, spec, cycle, infer, save):
    """Resume after each completed local call. The planner never sees held-out questions or answers."""
    state = cycle.get("checkpoint")
    if not state:
        state = await design(local, spec, cycle, infer)
        save(state)
    if state.get("protocol_version", 1) >= 4:
        await run_runtime(state, local, spec["recipe"], infer, save)
        result = summarize(state)
        finish_runtime(result, state, spec["recipe"])
        return result
    arms = [("baseline", "live policy", spec["recipe"]), ("candidate", "clone", state["recipe"])]
    if _has_parent_arm(state):
        arms.append(("parent", "parent", state["parent_recipe"]))
    systems = [conversation_prompt(local.VIOLETT_EXPANSION, recipe=recipe) for _, _, recipe in arms]
    while state["done"] < state["total"]:
        pair_index, side = divmod(len(state["replies"]), len(arms))
        if pair_index == len(state["cases"]):
            state["cases"].append(_confirmation(state))
        case = state["cases"][pair_index]
        who = arms[side][1]
        reply = await infer(f"{who} · {case['case']}", systems[side], case["question"], seed=case["seed"],
                            role=arms[side][0])
        state["replies"].append(reply)
        state["done"] += 1
        next_index, next_side = divmod(len(state["replies"]), len(arms))
        if next_index < len(state["cases"]):
            state["current_case"] = state["cases"][next_index]["case"]
            state["current_group"] = state["cases"][next_index]["group"]
        else:
            state["current_case"] = "Independent-seed confirmation" if next_index < PAIR_COUNT else "Complete"
            state["current_group"] = "confirmation" if next_index < PAIR_COUNT else "complete"
        state["current_side"] = arms[next_side][0]
        save(state)
    return summarize(state)
