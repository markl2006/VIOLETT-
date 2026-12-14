"""Design, build and test an isolated local assistant feature. Results are reports only."""

import asyncio
import hashlib
import json
from pathlib import Path
from time import monotonic

from violett import (
    assistant_benchmarks, feature_exoskeleton as exo, feature_experiments_cases, inference_variants, reply_policy,
)
from violett.feature_lab_store import (
    ArtifactMismatch, checkpoint, current_work, encode, feature_lab_detail, feature_lab_snapshot,
    initialize_feature_lab, load_copy, mark_artifact_failure, record_design,
)
from violett.inference_variants import (
    LIVE_MAX_TOKENS, LIVE_TEMPERATURE, conversation_context, final_messages, preparation_messages,
    preparation_schema, resolve_variant,
)
from violett.reply_policy import conversation_prompt


# Pin these bytes to the loaded worker. An edit on disk takes effect with the next process.
_INTERPRETER = Path(exo.__file__).read_bytes()
_ENGINE = hashlib.sha256(_INTERPRETER + b"".join(
    Path(path).read_bytes() for path in (
        feature_experiments_cases.__file__, assistant_benchmarks.__file__, inference_variants.__file__,
        reply_policy.__file__, __file__, Path(__file__).with_name("local_s2s_engine.py"),
    )
)).hexdigest()


def _plan(work):
    recent = work["recent"]
    counts = {key: sum(r["objective"] == key for r in recent[:6]) for key in exo.FEATURE_BRIEFS}
    stalled = recent and recent[0]["outcome"] in {"duplicate", "inactive", "failed"}
    ceiling = min(counts.values()) + (0 if stalled else 1)
    eligible = [key for key, count in counts.items() if count <= ceiling]
    schema = {"type": "object", "required": ["objective", "name", "idea"], "additionalProperties": False,
              "properties": {"objective": {"enum": eligible}, "name": {"type": "string"},
                             "idea": {"type": "string"}}}
    return [
        {"role": "system", "content": (
            "You are Violett's local feature developer. Choose one area and invent a useful, concrete feature for "
            "a copy of the assistant. You can write a program that detects conversational requests, extracts "
            "attributed excerpts from the conversation, groups them for the answering model, counts matching "
            "items, or totals explicit time estimates. Choose an "
            "approach the lab has not recently tried. Give it a plain short name. In idea, describe the feature "
            "and the benefit in one sentence. Return only the requested JSON."
        )},
        {"role": "user", "content": encode({"areas": {key: exo.FEATURE_BRIEFS[key] for key in eligible},
                                            "recent_experiments": recent,
                                            "compiler_feedback": [r["error"] for r in work["attempts"] if r["error"]]})},
    ], schema, eligible


def _validate_plan(raw, eligible):
    plan = json.loads(raw)
    if not isinstance(plan, dict) or plan.get("objective") not in eligible:
        raise ValueError("Choose one of the available feature areas.")
    name, idea = plan.get("name"), plan.get("idea")
    if not isinstance(name, str) or not isinstance(idea, str):
        raise ValueError("Include a short name and a concrete, single-sentence idea.")
    name, idea = " ".join(name.split()), " ".join(idea.split())
    if not (2 <= len(name) <= 120 and 5 <= len(idea) <= 500):
        raise ValueError("Keep the name under 120 characters and the idea under 500 characters.")
    return plan["objective"], name, idea


def _messages(case, work, expansion):
    recipe = json.loads(work["recipe"])
    turns = case["messages"]
    messages = [{"role": "system", "content": conversation_prompt(expansion, recipe=recipe)},
                *conversation_context(turns[:-1], turns[-1]["content"]), turns[-1]]
    return messages, resolve_variant(recipe, messages)


def _probe(source, work, expansion):
    # Separate private probes distinguish new behavior from renamed or reordered equivalent source.
    outcomes = []
    active = 0
    targets = 0
    for case in exo.build_cases(work["objective"], 0x71F2):
        messages, _ = _messages(case, work, expansion)
        changed = exo.apply_features(source, messages)
        outcomes.append(changed)
        if case["group"] != "control":
            targets += 1
            active += int(changed != messages)
    return hashlib.sha256(encode(outcomes).encode()).hexdigest(), active, targets


async def _design(worker, local, work, interpreter):
    designing = work["status"] == "designing"
    if designing:
        messages, schema, eligible = _plan(work)
    else:
        examples = exo.build_cases(work["objective"], work["seed"] ^ 0x3C4F)
        example = next(case["messages"] for case in examples if case["group"] == "development")
        messages = exo.author_messages(work["objective"], previous={
            "current_feature_to_implement": work["idea"],
            "compiler_feedback": [r["error"] for r in work["attempts"] if r["error"]],
            "recent_results": [{"name": r["name"], "summary": r["summary"][:160]} for r in work["recent"][:3]],
        }, example=example)
        if work["attempts"] and work["attempts"][-1]["stage"] == "building":
            attempt = work["attempts"][-1]
            messages.extend([{"role": "assistant", "content": attempt["reply"]},
                             {"role": "user", "content": "Revise this feature. " + attempt["error"]}])
        schema = exo.author_schema(work["objective"])
    result = await worker.infer(
        local, messages, work["phase"], {"feature_variant_id": work["id"], "feature_name": work["name"]},
        max_tokens=210 if designing else 700, seed=work["seed"] + len(work["attempts"]),
        private=True, response_schema=schema, role="designer", temperature=0.65,
    )
    error = ""
    try:
        if designing:
            update = {"plan": _validate_plan(result["reply"], eligible)}
        else:
            source = exo.compile_feature(result["reply"], work["objective"])
            behavior, active, total = _probe(source, work, local.VIOLETT_EXPANSION)
            update = {"source": source, "behavior": behavior}
            if active:
                update["cases"] = exo.build_cases(work["objective"], work["seed"])
            else:
                error = ("The compiled program did not activate on any target probe. Broaden its activation or "
                         "use general cues from everyday requests instead of particular names or deadlines.")
                update["inactive_probes"] = total
    except (TypeError, ValueError, KeyError) as exc:
        await asyncio.to_thread(record_design, worker.store, worker.owner, work, result, str(exc)[:300])
        return
    await asyncio.to_thread(record_design, worker.store, worker.owner, work, result, error, **update)
    if "source" in update:
        # Retain the working source of a valid duplicate as well as sources that enter testing.
        with worker.store.connect() as conn:
            saved = conn.execute("SELECT source FROM feature_variants WHERE id=?", (work["id"],)).fetchone()[0]
        if saved is not None:
            await asyncio.to_thread(load_copy, worker.store, dict(work, source=saved), "variant", interpreter)


async def _answer(worker, local, work, arm, source):
    case = work["case"]
    conversation, route = _messages(case, work, local.VIOLETT_EXPANSION)
    messages = exo.apply_features(source, conversation)
    changed = conversation != messages
    if arm == "variant" and not changed:
        # The local method, input, seed and all inference settings are identical.
        result = dict(work["base_answer"], reused=True, changed=False)
        await asyncio.to_thread(checkpoint, worker.store, worker.owner, work, "variant_answer", result)
        return
    context = {"feature_variant_id": work["id"], "feature_name": work["name"], "split": case["group"],
               "case_index": work["done"]}
    role = "baseline" if arm == "base" else "candidate"
    phase = f"Testing the {arm} · {case['group']} · {work['done'] + 1} of {work['total']}"
    seed = (work["seed"] + work["done"] * 131) % (2**31 - 1)
    prep = work[arm + "_preparation"]
    if route and route.preparation_tokens and prep is None:
        prep = await worker.infer(local, preparation_messages(route, messages), phase + " · preparing", context,
                                  max_tokens=route.preparation_tokens, temperature=route.preparation_temperature,
                                  seed=(seed + 7919) % (2**31 - 1), response_schema=preparation_schema(route),
                                  private=True, role=role)
        await asyncio.to_thread(checkpoint, worker.store, worker.owner, work, arm + "_preparation", prep)
        return
    final = final_messages(route, messages, prep["reply"] if prep else None)
    result = await worker.infer(local, final, phase, context, max_tokens=LIVE_MAX_TOKENS,
                                temperature=route.final_temperature if route else LIVE_TEMPERATURE, seed=seed,
                                model_key=route.model_key if route else "live", private=True, role=role)
    result.update(passed=exo.grade(case, result["reply"]), changed=changed,
                  route=route.key if route else "direct", reused=False, calls=1 + int(bool(prep)))
    if prep:
        result["tokens"] += prep["tokens"]
        result["duration_ms"] += prep["duration_ms"]
    await asyncio.to_thread(checkpoint, worker.store, worker.owner, work, arm + "_answer", result)


def _completion(store, idx):
    with store.connect() as conn:
        rows = conn.execute("SELECT status,outcome FROM feature_variants WHERE id<=? ORDER BY id DESC LIMIT 5", (idx,)).fetchall()
        if not rows or rows[0]["status"] in ("designing", "building", "testing"):
            return None
        streak = 0
        for r in rows:
            if r["status"] not in ("failed", "duplicate") and r["outcome"] != "inactive":
                break
            streak += 1
        return min(12, 3**streak) if streak else 0


async def run_feature_lab_batch(worker, local, spec):
    worker.revision, worker.pace = spec["revision"], spec["pace"]
    model = await asyncio.to_thread(local.lab_model_name)
    inventory = await asyncio.to_thread(local.lab_model_inventory)
    deadline = monotonic() + 8
    while True:
        if worker.foreground_busy():
            return "Waiting for conversation to finish", 3
        work = await asyncio.to_thread(current_work, worker.store, worker.owner, spec, model, inventory, _ENGINE)
        if work is None:
            return "Checking the current base", 0
        try:
            base = await asyncio.to_thread(load_copy, worker.store, work, "base", _INTERPRETER)
            if work["status"] == "testing":
                trial = await asyncio.to_thread(load_copy, worker.store, work, "variant", _INTERPRETER)
                if work["base_answer"] is None:
                    await _answer(worker, local, work, "base", base)
                else:
                    await _answer(worker, local, work, "variant", trial)
            else:
                await _design(worker, local, work, _INTERPRETER)
        except ArtifactMismatch:
            await asyncio.to_thread(mark_artifact_failure, worker.store, worker.owner, work)
        delay = await asyncio.to_thread(_completion, worker.store, work["id"])
        if delay is not None:
            return "Preparing the next experiment", delay
        if monotonic() >= deadline:
            return "Continuing feature development", 0
