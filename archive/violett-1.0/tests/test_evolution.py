import asyncio
import sys
from datetime import datetime, timezone
from types import SimpleNamespace

import pytest

from violett.evolution import VERIFICATION_SEEDS, EvolutionWorker, available_recipes
from violett.evolution_store import LabStore, ReviewError
from violett.lab_benchmarks import BENCHMARK_VERSION, HOLDOUT, TRIALS
from violett.lab_objective import rule_search_total
from violett.learning import PRACTICE_VERSION, discovery_signals
from violett.reply_policy import RULES, conversation_prompt


def test_local_evolution_tests_a_variant_before_review_and_applies_only_on_approval(tmp_path):
    store = LabStore(tmp_path / "lab.sqlite3")
    store.initialize()
    store.enable(True)
    worker = EvolutionWorker(store, lambda: False)
    assert store.claim(worker.owner)
    assert not store.claim("another hub")
    state = store.begin_round(worker.owner)
    replies = {
        case.prompt: reply
        for case, reply in zip(
            TRIALS + HOLDOUT,
            (
                "180", "Which text should I shorten?", "42 grams", "I cannot verify that.",
                "That bracket breaking again sounds frustrating. Inspect the fracture surface.", "Mars",
                "B3 3", "The actual temperature is unknown.",
                "24", "Which deadline?", "18 degrees Celsius", "I can't verify that.",
                "That frame alignment sounds frustrating. Check the hole spacing.", "Tokyo",
                "D5 1", "The actual arrival day is unknown.",
            ),
        )
    }

    async def completion(messages, max_tokens, foreground_busy, *, seed, slot):
        prompt = messages[-1]["content"]
        if prompt not in replies:
            reply = '{"choice":1,"name":"Fixture candidate","hypothesis":"Better answer-only compliance"}'
        elif prompt == HOLDOUT[0].prompt and not any(rule in messages[0]["content"] for rule in RULES.values()):
            reply = "Two dozen eggs is twenty-four."
        else:
            reply = replies[prompt]
        return {"reply": reply, "duration_ms": 12, "tokens": 10}

    model = SimpleNamespace(
        lab_model_name=lambda: "test local model", lab_completion=completion, VIOLETT_EXPANSION="test expansion"
    )
    asyncio.run(worker.experiment(model, state))

    snapshot = store.snapshot()
    proposal, = snapshot["proposals"]
    assert proposal["heldout_gain"] == 2
    assert proposal["confirmed_gain"] == 2
    assert snapshot["recipe"] == []
    assert snapshot["tokens"] == 10 * (1 + 2 * (len(TRIALS) + len(HOLDOUT) + 1))
    assert len(list(store.journal())) >= 28
    store.review("approve", proposal["id"])
    assert store.settings()["recipe"] == proposal["recipe"]
    approved = conversation_prompt("test expansion", recipe=store.settings()["recipe"])
    assert all(RULES[key] in approved for key in proposal["recipe"])
    with pytest.raises(ReviewError):
        store.review("approve", proposal["id"])
    store.review("rollback")
    assert store.settings()["recipe"] == []


def test_failed_candidate_is_pruned_and_keeps_an_audit_record(tmp_path):
    store = LabStore(tmp_path / "lab.sqlite3")
    store.initialize()
    store.finish_candidate("0:model:ground", {"id": "lost", "name": "Grounded", "survives": False, "revision": 0})
    assert store.population(0) == []
    assert store.tried("0:model:") == {"ground"}
    assert [event["kind"] for event in store.snapshot()["events"]] == ["pruned", "evaluation"]


def test_fast_batch_exposes_one_running_clone_and_distinct_queued_variants(monkeypatch, tmp_path):
    store = LabStore(tmp_path / "lab.sqlite3")
    store.initialize()
    assert store.snapshot()["pace"] == "balanced"
    store.enable(True)
    worker = EvolutionWorker(store, lambda: False)
    assert store.claim(worker.owner)
    store.release(worker.owner, "Between batches", 120)
    store.set_pace("fast")
    assert store.snapshot()["retry_in"] == 0
    assert store.claim(worker.owner)
    statuses = []

    async def plan(local, spec, model_name, parent, options):
        recipe = list(options[0])
        name = ",".join(recipe)
        return {"id": name, "name": name, "revision": spec["revision"], "recipe": recipe, "status": "queued"}

    async def evaluate(local, spec, prefix, candidate):
        active = store.snapshot()["clones"]
        states = [clone["status"] for clone in active]
        statuses.append(states)
        assert active[0]["id"] == candidate["id"]
        assert len({clone["id"] for clone in active}) == len(active)
        candidate.update(survives=False)
        store.finish_candidate(prefix + candidate["id"], candidate, worker.owner)

    monkeypatch.setattr(worker, "plan_candidate", plan)
    monkeypatch.setattr(worker, "evaluate_candidate", evaluate)
    model = SimpleNamespace(lab_model_name=lambda: "test model")
    asyncio.run(worker.experiment(model, store.begin_round(worker.owner)))

    assert statuses == [["running", "queued", "queued"], ["running", "queued"], ["running"]]
    assert store.snapshot()["clones"] == []


def test_exhausted_search_retests_survivor_with_distinct_seeds(monkeypatch, tmp_path):
    store = LabStore(tmp_path / "lab.sqlite3")
    store.initialize()
    store.enable(True)
    worker = EvolutionWorker(store, lambda: False)
    assert store.claim(worker.owner)
    survivor = {
        "id": "kept", "name": "Grounded", "model": "test model", "recipe": ["ground"],
        "survives": True, "proposal": False, "revision": 0, "benchmark": BENCHMARK_VERSION,
        "confirmed_gain": 0, "heldout_gain": 0, "trial_gain": 0, "median_ms": 1,
    }
    store.finish_candidate("test:ground", survivor)
    monkeypatch.setattr("violett.evolution.available_recipes", lambda *_: [])

    async def evaluate(local, name, recipe, cases, number, expansion, seed):
        assert store.snapshot()["clones"][0]["id"] == "kept"
        return [{"name": case.name, "checks": {"required": True}} for case in cases]

    monkeypatch.setattr(worker, "evaluate", evaluate)
    model = SimpleNamespace(lab_model_name=lambda: "test model", VIOLETT_EXPANSION="test expansion")
    for _ in range(2):
        asyncio.run(worker.experiment(model, store.begin_round(worker.owner)))

    verified, = store.population(0)
    assert [run["seed"] for run in verified["verification_runs"]] == list(VERIFICATION_SEEDS[:2])
    assert store.snapshot()["clones"] == []


def test_objective_distinguishes_finished_search_and_real_recent_work(tmp_path):
    store = LabStore(tmp_path / "lab.sqlite3")
    store.initialize()
    store.enable(True)
    assert store.claim("worker")
    combinations = rule_search_total()
    with store.connect() as conn:
        conn.executemany("INSERT INTO tried VALUES (?)", [
            (f"0:{BENCHMARK_VERSION}:model:{index}",) for index in range(combinations)
        ])
    store.release("worker", "All planned tests complete", 3600)

    snapshot = store.snapshot()
    assert snapshot["objective"]["status"] == "complete"
    assert snapshot["objective"]["steps"][0]["done"] == combinations
    assert snapshot["recent_work"]["calls"] == 0

    store.enqueue_learning("confidence_followup", {"planned_replies": 18})
    assert store.claim("worker")
    job = store.take_learning()
    store.update_learning_progress(job["id"], 6, 18)
    store.event("inference", "Reviewed reply", {"tokens": 45, "duration_ms": 300})
    snapshot = store.snapshot()
    assert snapshot["objective"]["status"] == "running"
    assert snapshot["objective"]["steps"][0] == {"label": "Model replies evaluated", "done": 6, "total": 18}
    assert snapshot["recent_work"] == {"window_seconds": 300, "calls": 1, "tokens": 45, "compute_ms": 300}

    store.update_learning_progress(job["id"], 18, 18)
    store.finish_learning(job, "complete", {"revision": 0, "objective_summary": "Evaluated 9 pairs.", "regressions": 1})
    assert store.snapshot()["objective"]["reason"] == "Evaluated 9 pairs."


def test_approved_discovery_stays_in_regular_sweep():
    from violett.discovery_rules import DISCOVERY_RULES

    discovery_rule = next(iter(DISCOVERY_RULES))
    base = ["verify", discovery_rule]
    options = available_recipes(base, None, set())
    assert len(options) == rule_search_total()
    assert all(discovery_rule in recipe and set(recipe) != set(base) for recipe in options)
    assert DISCOVERY_RULES[discovery_rule] in conversation_prompt("test", options[0])
    signature = ",".join(options[0])
    assert options[0] not in available_recipes(base, None, {signature})


def test_composed_method_persists_in_order_and_applies_only_known_steps():
    from violett.discovery_methods import build_method, method_text

    method = build_method("memory", [2, "3", 10])
    assert method == "discovery.method.memory.2.3.10"
    sentence = method_text(method)
    assert sentence in conversation_prompt("test", [method])
    assert sentence.index("order updates") < sentence.index("discard values") < sentence.index("original facts")
    assert sentence not in conversation_prompt("test")
    assert build_method("memory", [1, "1"]) is None
    assert build_method("memory", [True, 2]) is None
    assert method_text("discovery.method.memory.2.extra instruction") is None


def test_discovery_signals_count_observed_misses_without_private_text():
    report = {"cases": [
        {"case": "Newest correction", "passed": False}, {"case": "Grounded detail", "passed": True},
        {"case": "Unknown action", "passed": False},
    ]}
    signals = discovery_signals(report, [
        {"note": "She forgot my private project name", "sequence": 42}, "The count was wrong",
        "Mispronounced a project name", "", "Lost the context when I paused",
    ])
    assert sorted((s["skill"], s["source"], s["count"]) for s in signals) == [
        ("action_grounding", "practice miss", 1), ("project_recall", "practice miss", 1),
        ("project_recall", "reply flag", 1), ("turn_continuity", "reply flag", 1),
    ]
    assert not any("private" in str(signal) for signal in signals)
    assert [s["latest_flag"] for s in signals if "latest_flag" in s] == [42]


def test_legacy_discovery_comparisons_remain_readable_and_reproducible(monkeypatch, tmp_path):
    from violett.inference_variants import ALTERNATE_WEIGHTS, INFERENCE_VARIANTS

    store = LabStore(tmp_path / "lab.sqlite3")
    store.initialize()
    store.enable(True)
    store.set_pace("fast")
    foreground = False
    worker = EvolutionWorker(store, lambda: foreground)
    date = datetime.now(timezone.utc).date().isoformat()
    store.enqueue_learning("practice", {}, f"practice:{PRACTICE_VERSION}:{date}:0")
    store.finish_learning(store.take_learning(), "complete", {"revision": 0, "passed": 1, "total": 1, "cases": []})
    calls = []

    async def completion(messages, max_tokens, foreground_busy, *, seed, response_schema=None, slot,
                         temperature=0.3, model_key="live"):
        with slot as admitted:
            assert admitted
            calls.append((messages[-1]["content"], model_key))
            activity = store.snapshot()["inference"]
            if activity["role"] == "planner":
                assert response_schema
            else:
                assert activity["role"] in {"baseline", "candidate", "parent"}
                if response_schema:
                    assert set(response_schema["required"]) in ({"quotes"}, {"draft"})
            filename = "separate-1b.gguf" if model_key == "bundled_1b" else "test.gguf"
            return {"reply": "{}", "duration_ms": 12, "tokens": 2, "model": filename}

    model = SimpleNamespace(lab_model_name=lambda: "test.gguf", VIOLETT_EXPANSION="test", lab_completion=completion,
                            available_lab_variants=lambda: list(INFERENCE_VARIANTS),
                            LabModelBusy=RuntimeError, ModelUnavailable=LookupError)
    monkeypatch.setitem(sys.modules, "violett.local_s2s_engine", model)
    monkeypatch.setattr("violett.evolution.get_gpu_telemetry", lambda: {"gpu_util_pct": 12, "free_vram_mb": 6000})
    monkeypatch.setattr("violett.evolution.available_recipes", lambda *_: [])

    for expected_cycles in (1, 2):
        assert store.claim(worker.owner)
        spec = store.begin_round(worker.owner)
        asyncio.run(worker.discover(model, spec))
        store.release(worker.owner, "Between batches", 0)
        snapshot = store.snapshot()
        assert snapshot["inference"] is None
        assert snapshot["retry_in"] == 0
        assert snapshot["discovery"]["totals"]["cycles"] == expected_cycles
    assert len(calls) == snapshot["recent_work"]["calls"]
    assert len({item["id"] for item in snapshot["discovery"]["recent"]}) == 2
    attempts = snapshot["discovery"]["recent"]
    assert attempts[1]["material_key"] == ALTERNATE_WEIGHTS.key + "." + attempts[1]["skill"]
    assert attempts[0]["material_key"] != attempts[1]["material_key"]
    assert attempts[1]["arm_compute"]["candidate"]["models"]["separate-1b.gguf"] > 0
    assert attempts[0]["arm_compute"]["candidate"]["calls"] > attempts[0]["arm_compute"]["baseline"]["calls"]
    assert attempts[0]["campaign_id"] == attempts[1]["campaign_id"]
    assert (attempts[0]["skill"], attempts[0]["challenge"]) == (attempts[1]["skill"], attempts[1]["challenge"])
    foreground = True
    assert store.claim(worker.owner)
    assert asyncio.run(worker.run_claimed()) == 3
    assert store.snapshot()["phase"] == "Waiting for conversation to finish"
    assert len(calls) == snapshot["recent_work"]["calls"]


def test_actual_model_slot_is_visible_only_to_the_current_worker_and_clears_on_failure(tmp_path):
    store = LabStore(tmp_path / "lab.sqlite3")
    store.initialize()
    store.enable(True)
    assert store.claim("first")
    activity = {"role": "parent", "phase": "Checking parent", "discovery_id": 14}
    with pytest.raises(ValueError, match="inference failed"):
        with store.inference_slot("first", 0, activity) as admitted:
            assert admitted
            assert store.snapshot()["inference"] == activity
            with store.inference_slot("other", 0, {"role": "candidate"}) as other:
                assert not other
            assert store.snapshot()["inference"] == activity
            raise ValueError("inference failed")
    assert store.snapshot()["inference"] is None


def test_missing_approved_weights_show_an_actionable_wait_without_comparing_a_fallback(monkeypatch, tmp_path):
    from violett.inference_variants import ALTERNATE_WEIGHTS

    store = LabStore(tmp_path / "lab.sqlite3")
    store.initialize()
    store.enable(True)
    worker = EvolutionWorker(store, lambda: False)
    assert store.claim(worker.owner)
    monkeypatch.setattr(store, "begin_round", lambda owner: {"recipe": [ALTERNATE_WEIGHTS.key]})
    monkeypatch.setitem(sys.modules, "violett.local_s2s_engine", SimpleNamespace(available_lab_variants=lambda: []))
    monkeypatch.setattr("violett.evolution.get_gpu_telemetry", lambda: {"gpu_util_pct": 0, "free_vram_mb": 6000})
    assert asyncio.run(worker.run_claimed()) == 60
    snapshot = store.snapshot()
    assert "Restore the approved" in snapshot["phase"] and snapshot["inference"] is None


def test_worked_examples_are_reviewable_and_only_apply_as_part_of_a_recipe():
    from violett.discovery_examples import EXAMPLE_RULES, example_strategy
    from violett.reply_policy import rule_text

    base = conversation_prompt("test")
    assert len(EXAMPLE_RULES) == 30
    rule, explanation = example_strategy("arithmetic", 1, 0)
    assert "22 - 8 = 14" in explanation
    assert explanation not in base
    assert rule_text(rule) == explanation
    assert explanation in conversation_prompt("test", [rule])
    assert rule_text("discovery.example.v1.unknown") is None
