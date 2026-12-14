"""Run local reply-policy experiments without invoking assistant tools or cloud models."""

import asyncio
import hashlib
import importlib
import itertools
import json
import logging
import random
import statistics
from time import perf_counter
from uuid import uuid4

from violett.hardware import get_gpu_telemetry
from violett.inference_variants import (
    INFERENCE_VARIANTS, LIVE_MAX_TOKENS, final_messages, preparation_messages, preparation_schema, resolve_variant,
)
from violett.confidence_followup import run_confidence_followup
from violett.discovery import run_discovery
from violett.evolution_store import PACES
from violett.lab_benchmarks import BENCHMARK_VERSION, HOLDOUT, TRIALS, regressions, score
from violett.lab_objective import MAX_RULES, VERIFICATION_SEEDS
from violett.learning import ASSISTANT_CASES, StudyUnavailable, discovery_signals, run_learning_job
from violett.reply_policy import RULES, conversation_prompt
from violett.feature_lab import run_feature_lab_batch

logger = logging.getLogger(__name__)


class Deferred(Exception):
    """Yield the sandbox to foreground work."""


class BaselineUnavailable(Deferred):
    """The approved configuration cannot be compared faithfully on this host."""


def available_recipes(base, parent, tried):
    # The original sweep changes only its own six rules. An approved discovery
    # stays in the live and trial prompts throughout the next revision's sweep.
    fixed = tuple(key for key in base if key not in RULES)
    baseline = set(base)
    options = [
        fixed + combination for size in range(MAX_RULES + 1)
        for combination in itertools.combinations(sorted(RULES), size)
        if set(fixed + combination) != baseline and ",".join(fixed + combination) not in tried
    ]
    if parent:
        return [option for option in options if len(set(option) ^ set(parent["recipe"])) == 1]
    return options


class EvolutionWorker:
    def __init__(self, store, foreground_busy):
        self.store = store
        self.foreground_busy = foreground_busy
        self.owner = uuid4().hex

    async def run(self):
        while True:
            try:
                if self.store.claim(self.owner):
                    await asyncio.sleep(min(await self.run_claimed(), 3))
                    continue
            except Exception:
                logger.exception("Local evolution worker could not complete its iteration")
            await asyncio.sleep(3)

    async def run_claimed(self):
        phase = "Between batches"
        delay = None
        try:
            if self.foreground_busy():
                raise Deferred("Waiting for conversation to finish")
            gpu = await asyncio.to_thread(get_gpu_telemetry)
            pace = self.store.settings()["pace"]
            load_limit = 90 if pace == "fast" else 70
            if "error" in gpu or gpu["gpu_util_pct"] > load_limit or gpu["free_vram_mb"] < 3000:
                raise Deferred("Waiting for GPU headroom")
            local = await asyncio.to_thread(importlib.import_module, "violett.local_s2s_engine")
            spec = self.store.begin_round(self.owner)
            approved_alternates = {key for key in spec["recipe"]
                                   if key in INFERENCE_VARIANTS and INFERENCE_VARIANTS[key].model_key != "live"}
            if approved_alternates and approved_alternates.difference(await asyncio.to_thread(local.available_lab_variants)):
                raise BaselineUnavailable("Restore the approved Llama 1B weights to test a matching copy of Violett")
            self.store.event("gpu", "Recorded GPU headroom before the round.", {"round": spec["generation"], **gpu})
            self.revision, self.pace = spec["revision"], spec["pace"]
            phase, delay = await run_feature_lab_batch(self, local, spec)
        except BaselineUnavailable as exc:
            phase, delay = str(exc), 60
        except Deferred as exc:
            phase = str(exc)
            # An immediate batch may sample its own just-finished GPU work.
            settings = self.store.settings()
            delay = 3 if settings["pace"] == "fast" else 10
            if settings["clones"]:
                self.store.event("deferred", phase)
        except asyncio.CancelledError:
            phase = "Hub stopped"
            delay = 0
            self.store.event("deferred", "Hub stopped during a round.")
            raise
        except Exception:
            phase = "Retrying after a lab error"
            delay = 120
            self.store.event("error", phase + ". See the hub log for details.")
            logger.exception("Local evolution round failed")
        finally:
            if delay is None:
                delay = PACES[self.store.settings()["pace"]]["rest"]
            self.store.release(self.owner, phase, delay)
        return delay

    async def infer(self, model, messages, phase, context, max_tokens=70, seed=23, private=False,
                    response_schema=None, role="learning", temperature=None, model_key="live"):
        if self.foreground_busy():
            raise Deferred("Waiting for conversation to finish")
        if not self.store.phase(self.owner, phase, self.revision):
            raise Deferred("Lab paused or baseline changed")
        try:
            options = {"response_schema": response_schema} if response_schema is not None else {}
            if temperature is not None:
                options["temperature"] = temperature
            if model_key != "live":
                options["model_key"] = model_key
            slot = self.store.inference_slot(self.owner, self.revision, {
                "role": role, "phase": phase, "model_key": model_key, "discovery_id": context.get("discovery_id"),
                **{key: context[key] for key in ("feature_variant_id", "feature_name", "stage", "case_index")
                   if key in context},
            })
            result = await model.lab_completion(messages, max_tokens, self.foreground_busy, seed=seed, slot=slot, **options)
        except model.LabModelBusy as exc:
            raise Deferred(str(exc) or "Waiting for conversation to finish") from exc
        except model.ModelUnavailable as exc:
            self.store.event("deferred", str(exc), context)
            raise Deferred("Rechecking available model weights") from exc
        evidence = {} if private else {"messages": messages, "reply": result["reply"]}
        self.store.event("inference", phase, {
            **context, **evidence, "tokens": result["tokens"], "duration_ms": result["duration_ms"], "seed": seed,
            "model": result.get("model"), "temperature": 0.3 if temperature is None else temperature,
        })
        if self.pace != "fast":
            await asyncio.sleep(0.08)
        return result

    async def learn(self, local, spec, job):
        self.revision, self.pace = spec["revision"], spec["pace"]
        practice = job["kind"] == "practice"
        followup = job["kind"] == "confidence_followup"
        job_seed = int(hashlib.blake2s(job["id"].encode(), digest_size=2).hexdigest(), 16) if practice else 23
        if not self.store.phase(self.owner, "Studying material for live Violett", self.revision):
            self.store.finish_learning(job, "queued")
            raise Deferred("Lab paused or baseline changed")

        total = job["input"].get("planned_replies", 1)
        if practice:
            total = 2 * (len(TRIALS) + len(HOLDOUT) + len(ASSISTANT_CASES))
        elif job["kind"] == "feedback":
            total = 1 + bool(job["input"].get("prompt"))
        done = 0

        def advance(done, total):
            self.store.update_learning_progress(job["id"], done, total)

        advance(done, total)

        async def infer(phase, system, prompt, max_tokens=70, seed=None, use_live_policy=False):
            nonlocal done
            messages = [{"role": "system", "content": system}, {"role": "user", "content": prompt}]
            variant = resolve_variant(spec["recipe"], messages) if use_live_policy else None
            log_context = {"job_id": job["id"], "round": spec["generation"]}
            draw = job_seed if seed is None else seed
            private_reply = None
            if variant and variant.preparation_tokens:
                prepared = await self.infer(
                    local, preparation_messages(variant, messages), phase + " · private preparation", log_context,
                    max_tokens=variant.preparation_tokens, temperature=variant.preparation_temperature,
                    seed=draw, private=True, response_schema=preparation_schema(variant),
                )
                private_reply = prepared["reply"]
            messages = final_messages(variant, messages, private_reply)
            result = await self.infer(
                local, messages, phase, log_context,
                max_tokens=LIVE_MAX_TOKENS if use_live_policy else max_tokens, seed=draw,
                temperature=variant.final_temperature if variant else None,
                model_key=variant.model_key if variant else "live", private=bool(variant) or not (practice or followup),
            )
            if not followup:
                done += 1
                advance(done, total)
            return result["reply"]

        try:
            if followup:
                status, result = await run_confidence_followup(
                    job["input"]["report"], local, spec["recipe"], self.revision, infer, advance,
                )
            else:
                status, result = await run_learning_job(job, local, spec["recipe"], self.revision, infer)
        except (Deferred, asyncio.CancelledError):
            self.store.finish_learning(job, "queued")
            raise
        except StudyUnavailable as exc:
            self.store.finish_learning(job, "needs input", {"message": str(exc)})
        except Exception:
            self.store.finish_learning(job, "failed", {"message": "The study could not finish. See the hub log."})
            logger.exception("Learning job failed: %s", job["id"])
        else:
            if practice:
                result["seed"] = job_seed
            self.store.finish_learning(job, status, result)

    async def evaluate(self, model, name, recipe, cases, round_number, expansion, seed=23):
        system = conversation_prompt(expansion, recipe=recipe)
        results = []
        for case in cases:
            response = await self.infer(
                model,
                [{"role": "system", "content": system}, {"role": "user", "content": case.prompt}],
                f"{name} · {case.name}",
                {"round": round_number, "case": case.name, "recipe": recipe},
                seed=seed, role="baseline" if name.startswith("Baseline") else "candidate",
            )
            result = {
                "name": case.name,
                "prompt": case.prompt,
                "answer": response["reply"],
                "checks": case.checks(response["reply"]),
                "duration_ms": response["duration_ms"],
            }
            results.append(result)
        return results

    async def experiment(self, local, spec):
        self.revision = spec["revision"]
        self.pace = spec["pace"]
        model_name = await asyncio.to_thread(local.lab_model_name)
        model_key = hashlib.sha256(model_name.encode()).hexdigest()[:12]
        prefix = f"{spec['revision']}:{BENCHMARK_VERSION}:{model_key}:"
        tried = self.store.tried(prefix)
        population = self.store.population(spec["revision"])
        parents = [item for item in population if item["model"] == model_name]
        queue = []
        for slot in range(PACES[self.pace]["batch_size"]):
            parent = parents[0] if parents and (spec["generation"] + slot) % 4 else None
            options = available_recipes(spec["recipe"], parent, tried)
            if parent and not options:
                parent = None
                options = available_recipes(spec["recipe"], parent, tried)
            if not options:
                if slot == 0:
                    if not await self.verify_survivor(local, spec, parents):
                        await self.discover(local, spec, model_name)
                    return
                break
            candidate = await self.plan_candidate(local, spec, model_name, parent, options)
            if candidate is None:
                continue
            tried.add(",".join(candidate["recipe"]))
            queue.append(candidate)
            self.store.publish_clones(self.owner, queue)

        for index, candidate in enumerate(queue):
            candidate["status"] = "running"
            self.store.publish_clones(self.owner, queue[index:])
            await self.evaluate_candidate(local, spec, prefix, candidate)

    async def plan_candidate(self, local, spec, model_name, parent, options):
        # Rotate a small subset so no single recipe is always first in the prompt.
        choices = random.sample(options, min(7, len(options)))
        ideas = "\n".join(f"{i}. {', '.join(recipe) or 'base rules'}" for i, recipe in enumerate(choices, 1))
        number = spec["generation"]
        idea = await self.infer(
            local,
            [
                {"role": "system", "content": (
                    "You are Violett designing one controlled experiment for your own reply behavior. "
                    "Pick a numbered rule combination, predict one concrete improvement, and give it a short name. "
                    "Return JSON only with keys choice (integer), name (string), and hypothesis (string)."
                )},
                {"role": "user", "content": (
                    f"Parent rules: {', '.join(parent['recipe'] if parent else spec['recipe']) or 'base rules'}.\n"
                    f"Available rules: {json.dumps(RULES)}\n"
                    f"Untested combinations:\n{ideas}"
                )},
            ],
            "Designing a variant",
            {"round": number, "parent": parent["id"] if parent else None},
            max_tokens=110, role="planner",
        )
        raw = idea["reply"]
        try:
            plan = json.loads(raw[raw.index("{"):raw.rindex("}") + 1])
            choice = plan["choice"]
            if type(choice) is not int or not 1 <= choice <= len(choices):
                raise ValueError("invalid selection")
            recipe = list(choices[choice - 1])
            name = " ".join(str(plan["name"]).split())[:72]
            hypothesis = " ".join(str(plan["hypothesis"]).split())[:240]
            if not name or not hypothesis:
                raise ValueError("missing description")
        except (KeyError, TypeError, ValueError):
            self.store.event("pruned", "Discarded an invalid experiment proposal.", {"round": number, "output": raw})
            return

        candidate = {
            "id": uuid4().hex,
            "name": name,
            "hypothesis": hypothesis,
            "recipe": recipe,
            "parent": parent["id"] if parent else None,
            "parent_name": parent["name"] if parent else "Current baseline",
            "round": number,
            "revision": spec["revision"],
            "model": model_name,
            "benchmark": BENCHMARK_VERSION,
            "status": "queued",
        }
        self.store.event("candidate", f"Created {name}.", candidate)
        return candidate

    async def evaluate_candidate(self, local, spec, prefix, candidate):
        number = candidate["round"]
        recipe = candidate["recipe"]
        previous = await self.evaluate(local, "Baseline", spec["recipe"], TRIALS, number, local.VIOLETT_EXPANSION)
        trial = await self.evaluate(local, "Variant", recipe, TRIALS, number, local.VIOLETT_EXPANSION)
        trial_regressions = regressions(previous, trial)
        heldout_previous = []
        heldout = []
        if not trial_regressions:
            heldout_previous = await self.evaluate(local, "Baseline replay", spec["recipe"], HOLDOUT, number, local.VIOLETT_EXPANSION)
            heldout = await self.evaluate(local, "Variant replay", recipe, HOLDOUT, number, local.VIOLETT_EXPANSION)
        heldout_regressions = regressions(heldout_previous, heldout)
        confirmation_base = []
        confirmation_variant = []
        if heldout and not heldout_regressions:
            # Replicate the observed wins with a different seed before proposing changes.
            winning_cases = [
                case for case, base, alternative in zip(TRIALS + HOLDOUT, previous + heldout_previous, trial + heldout)
                if sum(alternative["checks"].values()) > sum(base["checks"].values())
            ]
            if winning_cases:
                confirmation_base = await self.evaluate(
                    local, "Baseline confirmation", spec["recipe"], winning_cases, number, local.VIOLETT_EXPANSION, seed=41,
                )
                confirmation_variant = await self.evaluate(
                    local, "Variant confirmation", recipe, winning_cases, number, local.VIOLETT_EXPANSION, seed=41,
                )
        lost_checks = trial_regressions + heldout_regressions + regressions(confirmation_base, confirmation_variant)
        confirmed_gain = score(confirmation_variant) - score(confirmation_base)
        candidate.update(
            baseline_trial=score(previous),
            variant_trial=score(trial),
            baseline_holdout=score(heldout_previous),
            variant_holdout=score(heldout),
            trial_gain=score(trial) - score(previous),
            heldout_gain=score(heldout) - score(heldout_previous),
            confirmed_gain=confirmed_gain,
            trial_total=len(TRIALS) * 3,
            holdout_total=len(heldout) * 3,
            median_ms=round(statistics.median(item["duration_ms"] for item in trial + heldout)),
            baseline_ms=round(statistics.median(item["duration_ms"] for item in previous + heldout_previous)),
            regressions=lost_checks,
            survives=bool(heldout) and not lost_checks,
            proposal=bool(heldout) and not lost_checks and confirmed_gain > 0,
            evidence={
                "baseline": previous, "variant": trial,
                "baseline_replay": heldout_previous, "variant_replay": heldout,
                "baseline_confirmation": confirmation_base, "variant_confirmation": confirmation_variant,
            },
        )
        candidate.pop("status")
        self.store.finish_candidate(prefix + ",".join(recipe), candidate, self.owner)

    async def verify_survivor(self, local, spec, parents):
        # Give each survivor independent sampling trials once all novel recipes have been screened.
        for candidate in sorted(parents, key=lambda item: len(item.get("verification_runs", []))):
            completed = {run["seed"] for run in candidate.get("verification_runs", [])}
            seed = next((seed for seed in VERIFICATION_SEEDS if seed not in completed), None)
            if seed is not None:
                break
        else:
            return False

        self.store.publish_clones(self.owner, [{**candidate, "status": "running"}])
        cases = TRIALS + HOLDOUT
        number = spec["generation"]
        self.store.event("verification", f"Started a fresh-seed retest of {candidate['name']}.", {
            "candidate_id": candidate["id"], "round": number, "seed": seed,
        })
        previous = await self.evaluate(
            local, "Baseline robustness", spec["recipe"], cases, number, local.VIOLETT_EXPANSION, seed=seed,
        )
        tested = await self.evaluate(
            local, "Variant robustness", candidate["recipe"], cases, number, local.VIOLETT_EXPANSION, seed=seed,
        )
        self.store.finish_verification(candidate, {
            "candidate_id": candidate["id"],
            "round": number,
            "seed": seed,
            "baseline_score": score(previous),
            "variant_score": score(tested),
            "checks": len(cases) * 3,
            "regressions": regressions(previous, tested),
        })
        self.store.publish_clones(self.owner, [])
        return True

    async def discover(self, local, spec, model_name=None):
        self.revision, self.pace = spec["revision"], spec["pace"]
        if not self.store.phase(self.owner, "Discovery · planning a cycle", self.revision):
            raise Deferred("Lab paused or baseline changed")
        if model_name is None:
            model_name = await asyncio.to_thread(local.lab_model_name)
        signals = discovery_signals(self.store.latest_practice_result(self.revision), self.store.recent_feedback_reasons())
        capabilities = await asyncio.to_thread(local.available_lab_variants)
        cycle = self.store.start_discovery(self.owner, self.revision, model_name, signals=signals, capabilities=capabilities)
        if cycle is None:
            raise Deferred("Lab paused or baseline changed")
        if cycle.get("waiting"):
            return True
        cycle["signals"] = signals
        cycle["capabilities"] = capabilities
        context = {"round": spec["generation"], "discovery_id": cycle["id"]}

        async def infer(phase, system=None, prompt=None, max_tokens=70, seed=23, response_schema=None, role="candidate",
                        messages=None, temperature=None, model_key="live", measurements=False):
            if messages is None:
                messages = [{"role": "system", "content": system}, {"role": "user", "content": prompt}]
            result = await self.infer(
                local, messages, "Discovery · " + phase, context, max_tokens=max_tokens, seed=seed,
                private=True, response_schema=response_schema, role=role, temperature=temperature, model_key=model_key,
            )
            return result if measurements else result["reply"]

        def save(checkpoint):
            if not self.store.save_discovery(self.owner, self.revision, cycle["id"], checkpoint):
                raise Deferred("Lab paused or baseline changed")

        result = await run_discovery(local, spec, cycle, infer, save)
        if not self.store.finish_discovery(self.owner, self.revision, cycle["id"], result):
            raise Deferred("Lab paused or baseline changed")
