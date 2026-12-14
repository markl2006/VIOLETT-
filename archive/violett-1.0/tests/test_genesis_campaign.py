import asyncio
import json
import sqlite3
import time

import pytest

from violett.genesis import campaign as engine
from violett.genesis import evaluation
from violett.genesis.retrieval import recipe
from violett.genesis.store import GenesisStore


@pytest.fixture
def ledger(tmp_path):
    store = GenesisStore(tmp_path / "genesis.sqlite")
    store.initialize()
    return store


def step(store, author=None):
    return asyncio.run(engine.run_next(store, author=author, predictor_factory=evaluation._trusted_predictor))


def finish(store, author=None):
    for _ in range(30):
        step(store, author)
        data = store.snapshot()
        if data["campaigns"][0]["status"] not in ("running", "queued"):
            store.flush_report()
            return data
    pytest.fail("The bounded experiment did not terminate.")


def test_reference_campaign_has_a_frozen_parent_blind_finalists_and_repeatable_report(ledger):
    c = ledger.start({"digest": "fixture"}, seed=87)
    result = finish(ledger)
    assert result["campaigns"][0]["status"] == "completed" and result["control"]["mode"] == "ready"
    variants = result["variants"]
    assert len(variants) == 4 and variants[0]["family"] == "baseline"
    assert variants[1]["parent_id"] == variants[2]["parent_id"] == variants[0]["id"]
    assert variants[3]["parent_id"] in {variants[1]["id"], variants[2]["id"]}
    assert all(v["source_hash"] for v in variants)
    details = [ledger.variant_detail(v["id"]) for v in variants]
    assert sum(d["confirmation"] is not None for d in details) == 2
    assert details[0]["confirmation"]["confirmation"]["split"] == "confirmation"
    assert details[1]["diff"] and details[1]["receipt"]["suite_hash"] == c["suite"]["suite_hash"]
    assert result["campaigns"][0]["usage"]["evolution"]["calls_reserved"] == 0
    assert "No coding-agent comparison" in result["campaigns"][0]["summary"]
    assert result["totals"]["releases"] == 0 and all(r["stage"] != "deployed" for r in result["releases"])
    ledger.record_verification(c["id"], "Fixture verification", {"prime_restarted": False})
    ledger.flush_report()
    path = ledger.path.parent / "development" / "Experiments" / f"campaign-{c['id']}.md"
    assert "prime_restarted" in path.read_text("utf8") and ledger.search("fictional")
    before = path.read_bytes()
    assert ledger.export_report(c["id"]).read_bytes() == before


def test_qwen_uses_matched_separate_budgets_and_no_hidden_examples_in_authoring(ledger):
    prompts = []
    async def author(messages, **kwargs):
        prompts.append(messages)
        assert not kwargs["cancelled"]()
        choices = kwargs["response_schema"]["properties"]["family"]["enum"]
        family = choices[0] if len(choices) == 1 else "keyword"
        program = recipe(family)
        if len(choices) > 1:
            program["coverage"] = [25, 35, 45, 55, 65][len(prompts) % 5]
        return {"reply": json.dumps(program), "tokens": 34, "prompt_tokens": 410, "duration_ms": 45, "model": "test-qwen"}

    c = ledger.start({"digest": "fixture"}, mode="qwen", seed=12)
    result = finish(ledger, author)
    assert result["campaigns"][0]["status"] == "completed" and len(prompts) == 6
    for arm in ("evolution", "control"):
        totals = result["campaigns"][0]["usage"][arm]
        assert totals["calls_reserved"] == totals["calls_metered"] == 3
        assert totals["output_tokens"] == 102 and totals["unresolved_output_tokens"] == 0
    assert c["budget"]["api_cents"] == 0 and "single-agent paired difference" in result["campaigns"][0]["summary"]
    assert all("holdout" not in json.dumps(p) and "confirmation_comparison" not in json.dumps(p) for p in prompts)
    assert len({r["arm"] for r in result["variants"]}) == 3
    authoring = ledger.variant_detail(result["variants"][1]["id"])["authoring"]
    assert len(authoring) == 1 and authoring[0]["seed"] == 14 and len(authoring[0]["prompt_hash"]) == 64
    assert authoring[0]["model"] == "test-qwen" and authoring[0]["output_cap"] == 384


def test_stop_blocks_late_results_and_rearm_preserves_cancelled_history(ledger):
    c = ledger.start({"digest": "fixture"}, mode="qwen", seed=8)
    assert step(ledger)
    called = False
    async def cancelled_author(messages, **opts):
        nonlocal called
        called = True
        ledger.control("emergency_stop")
        return {"reply": json.dumps(recipe("keyword")), "tokens": 8, "prompt_tokens": 80, "duration_ms": 12, "model": "fake"}
    step(ledger, cancelled_author)
    reopened = GenesisStore(ledger.path)
    reopened.initialize()
    assert called and reopened.snapshot()["control"]["mode"] == "emergency"
    assert reopened.snapshot()["campaigns"][0]["status"] == "cancelled"
    assert reopened.snapshot()["campaigns"][0]["usage"]["evolution"]["output_tokens"] == 8
    assert all(not r["source_hash"] for r in reopened.snapshot()["variants"] if r["arm"] == "evolution")
    with pytest.raises(ValueError):
        reopened.start({"digest": "fixture"})
    reopened.control("rearm")
    assert not step(reopened) and reopened.start({"digest": "fixture"}, seed=2)["id"] > c["id"]


def test_preempted_qwen_is_metered_and_partial_json_is_never_repaired(ledger):
    ledger.start({"digest": "fixture"}, mode="qwen", seed=8)
    assert step(ledger)
    async def preempted(messages, **kw):
        return {"reply":"{", "tokens":1, "prompt_tokens":320, "duration_ms":37,
                "model":"test-qwen", "interrupted":True}
    assert not step(ledger, preempted)
    snapshot = ledger.snapshot()
    assert snapshot["campaigns"][0]["usage"]["evolution"]["output_tokens"] == 1
    assert snapshot["campaigns"][0]["usage"]["evolution"]["calls_metered"] == 1
    assert next(v for v in snapshot["variants"] if v["arm"]=="evolution")["status"] == "queued"
    async def completed(messages, **kw):
        assert len(messages) == 2
        family = kw["response_schema"]["properties"]["family"]["enum"][0]
        return {"reply":json.dumps(recipe(family)), "tokens":14, "prompt_tokens":300,
                "duration_ms":28, "model":"test-qwen"}
    assert step(ledger, completed)
    assert ledger.snapshot()["campaigns"][0]["usage"]["evolution"]["output_tokens"] == 15


def test_pool_exhaustion_no_inference_and_nonadmitted_foreground_does_not_spend(ledger):
    class Foreground(Exception):
        admitted = False
    async def waiting(*args, **kwargs):
        raise Foreground()
    c = ledger.start({"digest": "fixture"}, mode="qwen", budget={"output_tokens":384})
    step(ledger)
    assert not step(ledger, waiting)
    assert ledger.snapshot()["campaigns"][0]["usage"]["evolution"]["calls_reserved"] == 0
    ledger.control("pause")
    assert not step(ledger)
    ledger.control("resume")
    async def failed(*args, **kwargs):
        raise RuntimeError("private exception")
    result = finish(ledger, failed)
    assert result["campaigns"][0]["status"] == "failed"
    for used in result["campaigns"][0]["usage"].values():
        assert used["calls_reserved"] == 1 and used["unresolved_output_tokens"] == 384
        assert used["calls_metered"] == 0
    assert not ledger.search("private exception")
    assert ledger.search("failed") and c["budget"]["output_tokens"] == 384


def test_wrong_db_refused_and_duplicate_start_atomic(ledger, tmp_path):
    other = tmp_path / "production.sqlite"
    with sqlite3.connect(other) as db:
        db.execute("CREATE TABLE private(x INTEGER)")
    with pytest.raises(ValueError):
        GenesisStore(other).initialize()
    with sqlite3.connect(other) as db:
        assert db.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall() == [("private",)]
    for budget in ({"api_cents": 1}, {"workers": 3}, {"generations": 0}):
        with pytest.raises(ValueError):
            ledger.start({"digest": "fixture"}, budget=budget)
    cid = ledger.start({"digest": "fixture"})["id"]
    with pytest.raises(ValueError):
        ledger.start({"digest": "fixture"})
    with ledger.connect(write=True) as db:
        db.execute("UPDATE campaigns SET started=? WHERE id=?", (time.time()-9000,cid))
    assert not step(ledger)
    assert ledger.snapshot()["campaigns"][0]["status"] == "cancelled"


def test_complementary_parent_keeps_a_useful_lower_scoring_lineage():
    def row(idx, accuracy, answers):
        return {"id": idx, "metrics": json.dumps({"accuracy":accuracy}), "receipt":json.dumps({
            "judgments":[{"id":n,"correct":v} for n,v in enumerate(answers)]})}
    strong = row(1, .8, [1,1,1,1,0])
    novel = row(2, .4, [0,0,0,1,1])
    assert engine._complementary_parent([strong, novel])["id"] == 2
