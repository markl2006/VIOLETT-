"""Execute only distinct local generations for the challengers sharing a test panel."""

import asyncio
import hashlib
import json
from time import monotonic

from violett.inference_variants import (
    LIVE_MAX_TOKENS, LIVE_REPEAT_PENALTY, LIVE_TEMPERATURE, final_messages, preparation_messages, preparation_schema,
)
from violett.learning import discovery_signals
from violett.tournament_protocol import route_plan


def _execution_key(model_name, messages, variant, seed):
    """Include every input that can change a reply. Cost and candidate display name are observations."""
    plan = {
        "version": 1, "model": model_name, "messages": messages, "seed": seed,
        "method": variant.key if variant else "direct",
        "model_key": variant.model_key if variant else "live",
        "temperature": variant.final_temperature if variant else LIVE_TEMPERATURE,
        "max_tokens": LIVE_MAX_TOKENS, "repeat_penalty": LIVE_REPEAT_PENALTY,
    }
    if variant and variant.preparation_tokens:
        plan["preparation"] = (preparation_messages(variant, messages), preparation_schema(variant),
                               variant.preparation_temperature, variant.preparation_tokens)
    else:
        plan["final_messages"] = final_messages(variant, messages)
    return hashlib.sha256(json.dumps(plan, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode()).hexdigest()


async def _answer(worker, local, spec, work, model_name, role):
    store = worker.store
    recipe = work["baseline_recipe"] if role == "baseline" else work["recipe"]
    case = work["case"]
    messages, variant = route_plan(recipe, case, local.VIOLETT_EXPANSION)
    seed = case["seed"]
    key = _execution_key(model_name, messages, variant, seed)
    cached = await asyncio.to_thread(store.tournament_cached_answer, work, key)
    if cached is not None:
        return await asyncio.to_thread(store.save_tournament_answer, worker.owner, spec["revision"],
                                       work, role, cached, cache_key=key, reused=True)

    context = {"tournament_id": work["id"], "candidate_id": work["candidate_id"],
               "candidate_name": work["name"], "stage": work["stage"], "case_index": work["case_index"],
               "role": role, "round": spec["generation"]}
    label = "Live Violett" if role == "baseline" else work["name"]
    phase = f"{work['stage'].capitalize()} · {label}"
    preparation = None
    if variant and variant.preparation_tokens:
        preparation = (work.get("preparation") or {}).get(role)
        if preparation is None:
            preparation = await worker.infer(
                local, preparation_messages(variant, messages), phase + " · preparing",
                context, max_tokens=variant.preparation_tokens, seed=(seed + 7919) % (2**31 - 1),
                role=role, private=True, temperature=variant.preparation_temperature,
                response_schema=preparation_schema(variant),
            )
            if not await asyncio.to_thread(store.save_tournament_preparation, worker.owner, spec["revision"],
                                           work, role, preparation):
                return False
    final = final_messages(variant, messages, preparation["reply"] if preparation else None)
    temperature = variant.final_temperature if variant else LIVE_TEMPERATURE
    answer = await worker.infer(local, final, phase + " · answering", context, max_tokens=LIVE_MAX_TOKENS,
                                seed=seed, role=role, private=True, temperature=temperature,
                                model_key=variant.model_key if variant else "live")
    answer.update(route=variant.key if variant else "direct", changed_input=final != messages,
                  prep_used=preparation is not None and final != messages, calls=1 + int(preparation is not None),
                  final_temperature=temperature)
    if preparation is not None:
        answer["duration_ms"] += preparation["duration_ms"]
        answer["tokens"] += preparation["tokens"]
        answer["preparation_model"] = preparation["model"]
    return await asyncio.to_thread(store.save_tournament_answer, worker.owner, spec["revision"],
                                   work, role, answer, cache_key=key)


async def run_tournament_batch(worker, local, spec):
    """Return early for live conversation or new learning jobs between short, continuous batches."""
    worker.revision, worker.pace = spec["revision"], spec["pace"]
    model_name = await asyncio.to_thread(local.lab_model_inventory)
    capabilities = await asyncio.to_thread(local.available_lab_variants)
    signals = discovery_signals(None, worker.store.recent_feedback_reasons())
    marker = max((s.get("latest_flag", 0) for s in signals), default=0)
    deadline = monotonic() + 8
    for _ in range(128):
        if worker.foreground_busy():
            return "Waiting for conversation to finish", 3
        work = await asyncio.to_thread(worker.store.next_tournament, worker.owner, worker.revision,
                                       model_name, capabilities, feedback_marker=marker)
        if work is None:
            return "Checking the current live version", 0
        if work.get("waiting"):
            return "All available challengers tested on the project handoff", 30
        if work["baseline"] is None and not await _answer(worker, local, spec, work, model_name, "baseline"):
            break
        if not await _answer(worker, local, spec, work, model_name, "candidate"):
            break
        if monotonic() >= deadline:
            break
    return "Continuing the project handoff tournament", 0
