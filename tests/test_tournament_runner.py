import asyncio
import json
import sys
from datetime import datetime, timezone
from types import SimpleNamespace

from violett.evolution import EvolutionWorker
from violett.evolution_store import LabStore
from violett.inference_variants import HANDOFF, INFERENCE_VARIANTS, REVISE, final_messages, scoped_key
from violett.learning import PRACTICE_VERSION
from violett.tournament_protocol import route_plan
from violett.tournament_runner import _execution_key, run_tournament_batch


def test_handoff_index_preserves_exact_speakers_and_only_enters_the_user_data():
    case = {"messages": [
        {"role": "user", "content": "I chose a copper mount. Only the cover can be changed."},
        {"role": "assistant", "content": "I suggested making a brass cover."},
        {"role": "user", "content": "Correction: use steel for the cover instead. What did I decide?"},
    ]}
    recipe = [scoped_key(HANDOFF.key, "turn_continuity")]
    messages, variant = route_plan(recipe, case, "test")
    assert variant.method == HANDOFF.key
    prepared = final_messages(variant, messages)
    data = json.loads(prepared[-1]["content"])
    assert data["user_request"] == case["messages"][-1]["content"]
    index = data["assistant_work"]["handoff_index"]
    assert any(row["speaker"] == "assistant" and row["excerpt"] == "I suggested making a brass cover." for row in index)
    for row in index:
        assert row["excerpt"] in messages[row["turn"]]["content"]
        assert row["excerpt"] not in prepared[0]["content"]
    same_route = [scoped_key(REVISE.key, "project_recall"), *recipe]
    other_messages, other_variant = route_plan(same_route, case, "test")
    assert _execution_key("primary", messages, variant, 42) == _execution_key("primary", other_messages, other_variant, 42)
    assert _execution_key("primary", messages, variant, 42) != _execution_key("primary", messages, None, 42)
    assert _execution_key("primary", messages, variant, 42) != _execution_key("primary", messages, variant, 43)


def test_archived_tournament_runner_shares_inference_across_competing_variants(monkeypatch, tmp_path):
    store = LabStore(tmp_path / "test.sqlite3")
    store.initialize()
    store.enable(True)
    store.set_pace("fast")
    date = datetime.now(timezone.utc).date().isoformat()
    store.enqueue_learning("practice", {}, f"practice:{PRACTICE_VERSION}:{date}:0")
    store.finish_learning(store.take_learning(), "complete", {"revision": 0, "passed": 1, "total": 1, "cases": []})
    calls = []

    async def completion(messages, max_tokens, foreground_busy, *, seed, slot, model_key="live", **options):
        with slot as admitted:
            assert admitted
            calls.append(model_key)
            props = (options.get("response_schema") or {}).get("properties", {})
            reply = '{"draft":"Working draft"}' if "draft" in props else "{}"
            return {"reply": reply, "tokens": 4, "duration_ms": 12,
                    "model": "alternate.gguf" if model_key == "bundled_1b" else "primary.gguf"}

    model = SimpleNamespace(lab_model_inventory=lambda: "primary.gguf + alternate.gguf",
                            available_lab_variants=lambda: list(INFERENCE_VARIANTS),
                            VIOLETT_EXPANSION="test", lab_completion=completion, LabModelBusy=RuntimeError,
                            ModelUnavailable=LookupError)
    monkeypatch.setitem(sys.modules, "violett.local_s2s_engine", model)
    monkeypatch.setattr("violett.evolution.get_gpu_telemetry", lambda: {"gpu_util_pct": 7, "free_vram_mb": 7000})
    worker = EvolutionWorker(store, lambda: False)
    assert store.claim(worker.owner)
    phase, delay = asyncio.run(run_tournament_batch(worker, model, store.begin_round(worker.owner)))
    assert delay == 0
    store.release(worker.owner, phase, delay)
    state = store.snapshot()
    tournament = state["tournament"]
    active = [c for c in tournament["challengers"] if c["status"] == "competing"]
    assert len(active) > 1 and all(c["done"] > 0 for c in active)
    assert state["inference"] is None and len(calls) == state["recent_work"]["calls"]
    with store.connect() as conn:
        reused, comparisons = conn.execute(
            "SELECT SUM(reused),COUNT(*) FROM tournament_answers WHERE entrant!=''"
        ).fetchone()
    assert reused > 0 and len(calls) < comparisons
    detail = store.tournament_candidate(tournament["run_id"], active[0]["id"])
    assert detail["stages"][0]["comparisons"]
