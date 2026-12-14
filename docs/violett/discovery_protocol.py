"""Matched trials of materially different, deployable local inference routes."""

from collections import defaultdict

from violett.inference_variants import (
    INFERENCE_VARIANTS, LIVE_MAX_TOKENS, LIVE_TEMPERATURE,
    conversation_context, final_messages, preparation_messages, preparation_schema, resolve_variant, scoped_key,
)
from violett.reply_policy import conversation_prompt


DEFAULT_ROUTE = "direct"
_PREFERRED = ("discovery.runtime.v1.alternate_weights", "discovery.runtime.v1.evidence",
              "discovery.runtime.v1.revise")


def _same_method(first, second):
    return (first and second and first.method == second.method
            and preparation_schema(first) == preparation_schema(second))


def material_recipe(base_recipe, key, *, skill=None):
    if key == DEFAULT_ROUTE:
        # A historical broad policy remains underneath more specific overrides.
        scopes = {INFERENCE_VARIANTS[rule].scope for rule in base_recipe if rule in INFERENCE_VARIANTS}
        scope = skill if skill in scopes else None
    else:
        scope = INFERENCE_VARIANTS[key].scope
    recipe = []
    replaced = False
    for rule in base_recipe:
        existing = INFERENCE_VARIANTS.get(rule)
        if existing is None or existing.scope != scope:
            recipe.append(rule)
        elif not replaced and key != DEFAULT_ROUTE:
            recipe.append(key)
            replaced = True
    if not replaced and key != DEFAULT_ROUTE:
        recipe.append(key)
    return recipe


def material_trials(capabilities, prior_outcomes, base_recipe=(), parent_recipe=None, *, skill=None):
    """Each supported route gets a clean test; allow one replication of a clean blind-panel gain."""
    available = set(capabilities)
    ordered = []
    current = [INFERENCE_VARIANTS[rule] for rule in base_recipe if rule in INFERENCE_VARIANTS]
    scoped_inventory = any(INFERENCE_VARIANTS[key].scope for key in available if key in INFERENCE_VARIANTS)
    for broad in _PREFERRED:
        scoped = scoped_key(broad, skill) if skill else None
        if scoped in available:
            previous = next((v for v in reversed(current) if v.scope in (None, skill)), None)
            if _same_method(previous, INFERENCE_VARIANTS[scoped]):
                continue
            ordered.append(scoped)
        elif broad in available and (not skill or not scoped_inventory):
            ordered.append(broad)
    target_scope = skill if scoped_inventory and skill else None
    if any(variant.scope == target_scope for variant in current):
        ordered.append(DEFAULT_ROUTE)
    tried = defaultdict(list)
    for result in prior_outcomes:
        tried[result.get("material_key")].append(result)
    new, rechecks = [], []
    for key in ordered:
        recipe = set(material_recipe(base_recipe, key, skill=skill))
        if recipe == set(base_recipe):
            continue
        history = tried[key]
        if not history:
            if parent_recipe is None or recipe != set(parent_recipe):
                new.append(key)
        elif len(history) == 1:
            result = history[0]
            gained = any((result.get(f"{group}_wins") if result.get(f"material_{group}_wins") is None
                          else result[f"material_{group}_wins"]) for group in ("heldout", "confirmation"))
            if (gained and not result.get("losses") and not result.get("parent_losses")
                    and not result.get("campaign_win") and result.get("status") != "rejected"):
                rechecks.append(key)
    return new + rechecks


def route_description(key, *, base_recipe=(), skill=None):
    if key == DEFAULT_ROUTE:
        if any(INFERENCE_VARIANTS[rule].scope == skill for rule in base_recipe if rule in INFERENCE_VARIANTS) and skill:
            return "Restore the underlying route for this skill", "Remove this skill's override and use the remaining approved settings."
        return "Single-pass live weights", "Answer directly with the live model and its usual decoding settings."
    variant = INFERENCE_VARIANTS[key]
    return variant.label, variant.description


def _messages(system, case):
    dialogue = case.get("messages") or [{"role": "user", "content": case["question"]}]
    latest = dialogue[-1]
    history = conversation_context(dialogue[:-1], latest["content"])
    return [{"role": "system", "content": system}, *history, latest]


def _arms(state, local, base_recipe):
    recipes = [("baseline", base_recipe), ("candidate", state["recipe"])]
    if state["parent_recipe"] is not None:
        recipes.append(("parent", state["parent_recipe"]))
    return [(role, recipe, conversation_prompt(local.VIOLETT_EXPANSION, recipe=recipe)) for role, recipe in recipes]


def setup_runtime(state, local, base_recipe, prior_outcomes, capabilities):
    arms = _arms(state, local, base_recipe)
    budget = 1
    for case in state["cases"]:
        for _, recipe, system in arms:
            variant = resolve_variant(recipe, _messages(system, case))
            budget += 1 + int(bool(variant and variant.preparation_tokens))
    name, description = route_description(state["material_key"], base_recipe=base_recipe, skill=state["skill"])
    state.update(total=budget, mechanism=name, mechanism_description=description, answer_execution=[],
                 capabilities=list(capabilities),
                 material_history=[{k: r.get(k) for k in (
                     "material_key", "heldout_wins", "confirmation_wins", "losses", "parent_losses",
                     "material_heldout_wins", "material_confirmation_wins", "campaign_win", "status",
                 )} for r in prior_outcomes],
                 arm_compute={role: {"calls": 0, "answers": 0, "tokens": 0, "duration_ms": 0,
                                     "changed_route_answers": 0, "alternate_weight_answers": 0,
                                     "usable_preparations": 0, "models": {}}
                              for role, _, _ in arms})
    _next_step(state, arms)


def _next_step(state, arms):
    index, side = divmod(len(state["replies"]), len(arms))
    if index >= len(state["cases"]):
        state.update(current_case="Complete", current_side="complete", current_group="complete", current_stage="complete")
        return
    case = state["cases"][index]
    role, recipe, system = arms[side]
    messages = _messages(system, case)
    variant = resolve_variant(recipe, messages)
    stage = "preparation" if variant and variant.preparation_tokens and "preparation" not in state else "answer"
    state.update(current_case=case["case"], current_side=role, current_group=case["group"], current_stage=stage)
    return case, role, messages, variant, stage


async def run_runtime(state, local, base_recipe, infer, save):
    arms = _arms(state, local, base_recipe)
    while (next_step := _next_step(state, arms)) is not None:
        case, role, messages, variant, stage = next_step
        preparing = stage == "preparation"
        prep_used = False
        seed = case["seed"]
        model_key = "live"
        max_tokens, temperature = LIVE_MAX_TOKENS, LIVE_TEMPERATURE
        if preparing:
            messages = preparation_messages(variant, messages)
            seed = (seed + 7919) % (2**31 - 1)
            max_tokens, temperature = variant.preparation_tokens, variant.preparation_temperature
        elif variant:
            if variant.preparation_tokens:
                original_messages = messages
                messages = final_messages(variant, messages, state["preparation"])
                prep_used = original_messages != messages
            temperature, model_key = variant.final_temperature, variant.model_key
        result = await infer(f"{role} {stage} · {case['case']}", messages[0]["content"], messages[-1]["content"],
                             messages=messages, measurements=True, max_tokens=max_tokens, temperature=temperature,
                             model_key=model_key, seed=seed, role=role,
                             **({"response_schema": preparation_schema(variant)} if preparing else {}))
        cost = state["arm_compute"][role]
        cost["calls"] += 1
        cost["duration_ms"] += result["duration_ms"]
        cost["tokens"] += result["tokens"]
        model = result["model"]
        cost["models"][model] = cost["models"].get(model, 0) + 1
        measurement = {"model": model, "tokens": result["tokens"], "duration_ms": result["duration_ms"]}
        if preparing:
            state["preparation"] = result["reply"]
            state["preparation_cost"] = measurement
        else:
            state.pop("preparation", None)
            state["replies"].append(result["reply"])
            state["answer_execution"].append({"final": measurement, "route": variant.key if variant else DEFAULT_ROUTE,
                                              "prep_used": prep_used, "preparation": state.pop("preparation_cost", None)})
            cost["answers"] += 1
            cost["changed_route_answers"] += int(bool(variant))
            cost["alternate_weight_answers"] += int(model_key != "live")
            cost["usable_preparations"] += int(prep_used)
        state["done"] += 1
        _next_step(state, arms)
        save(state)


def _material_difference(candidate, reference, material_key):
    different_weights = candidate["final"]["model"] != reference["final"]["model"]
    candidate_route, reference_route = (INFERENCE_VARIANTS.get(arm["route"]) for arm in (candidate, reference))
    if _same_method(candidate_route, reference_route):
        return False
    if material_key == DEFAULT_ROUTE:
        return different_weights or reference["prep_used"] or candidate["prep_used"]
    if candidate["route"] != material_key or candidate["route"] == reference["route"]:
        return False
    return candidate["prep_used"] if candidate["preparation"] else different_weights


def finish_runtime(result, state, base_recipe):
    roles = ("baseline", "candidate", "parent") if state["parent_recipe"] is not None else ("baseline", "candidate")
    wins = {role: defaultdict(int) for role in roles if role != "candidate"}
    different_models = 0
    identical = 0
    for index, row in enumerate(result["paired_results"]):
        start = index * len(roles)
        execution = dict(zip(roles, state["answer_execution"][start:start + len(roles)]))
        row["execution"] = execution
        identical += int(" ".join(row["candidate"].split()) == " ".join(row["baseline"].split()))
        baseline, candidate = execution["baseline"], execution["candidate"]
        different_weights = baseline["final"]["model"] != candidate["final"]["model"]
        different_models += int(different_weights)
        if row["candidate_passed"]:
            for role, panels in wins.items():
                if not row[f"{role}_passed"] and _material_difference(candidate, execution[role], state["material_key"]):
                    panels[row["group"]] += 1
    for group in ("heldout", "confirmation"):
        result[f"material_{group}_wins"] = min(panels[group] for panels in wins.values())
    result["identical_replies"] = identical
    result["different_model_answers"] = different_models
    result["objective_summary"] += f" {identical} of {result['pair_count']} final replies matched live Violett's wording."
    # Confirm a real difference was exercised. A non-triggering route must never
    # be promoted because independent model samples happened to score differently.
    if not (result["material_heldout_wins"] and result["material_confirmation_wins"]):
        if result["proposal"]:
            result["objective_summary"] += " The measured mechanism did not account for gains on both fresh panels."
        result.update(proposal=False, campaign_win=False)
        if not all(any(panels.values()) for panels in wins.values()):
            result["survives"] = False
    history = [*state["material_history"], result]
    remaining = material_trials(state["capabilities"], history, base_recipe, state["parent_recipe"], skill=state["skill"])
    result["campaign_saturated"] = not remaining and not result["campaign_win"]
    result["saturation_reason"] = ("All available inference methods and justified rechecks have been evaluated."
                                   if result["campaign_saturated"] else "")
