import asyncio
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from violett.evolution_store import LabStore
from violett.feature_lab import run_feature_lab_batch
from violett.feature_lab_store import feature_lab_detail, feature_lab_page, feature_lab_snapshot


def fixture(tmp_path, *, broken=False, inactive=False):
    store = LabStore(tmp_path / "labs.sqlite")
    store.initialize()
    store.enable(True)
    assert store.claim("features")
    calls = []
    program = {"when": "action_request", "split": "lines", "rules": [
        {"label": "open action", "speaker": "either", "terms": ["unobtainium" if inactive else "ready"], "match": "any",
         "take": 2, "order": "latest"}]}

    async def infer(local, messages, phase, context, **opts):
        assert context["feature_variant_id"] and opts["private"]
        calls.append((opts["role"], messages, opts["seed"]))
        if opts.get("response_schema") and "idea" in opts["response_schema"]["properties"]:
            reply = "invalid" if broken else json.dumps({
                "objective": "open_actions", "name": "Ready work", "idea": "Extract tasks marked ready for the next step."})
        elif opts.get("response_schema"):
            reply = json.dumps({"name": "open_actions", "reason": "Give Mark the ready items from working notes.",
                                "objective": "open_actions", "program": program})
        else:
            reply = "Needs more evidence."
        return {"reply": reply, "tokens": 5, "duration_ms": 9, "model": "local.gguf"}

    worker = SimpleNamespace(owner="features", store=store, foreground_busy=lambda: False, infer=infer)
    local = SimpleNamespace(lab_model_inventory=lambda: '[["local.gguf", [5,1]]]',
                            lab_model_name=lambda: "local.gguf", VIOLETT_EXPANSION="test")
    return store, worker, local, calls


def finish(store, worker, local):
    async def run():
        for _ in range(60):
            phase, delay = await run_feature_lab_batch(worker, local, store.settings())
            if phase == "Preparing the next experiment":
                return delay
        pytest.fail("The experiment never finished")
    return asyncio.run(run())


def test_builds_separate_reproducible_copies_and_reports_measured_results(tmp_path):
    store, worker, local, calls = fixture(tmp_path)
    assert finish(store, worker, local) == 0
    with store.connect() as conn:
        view = feature_lab_snapshot(conn)
    assert view["total"] == 1 and view["active"] is None
    result = feature_lab_detail(store, view["variants"][0]["id"])
    assert result["name"] == "Ready work" and result["source"]["features"][0]["name"] == "open_actions"
    assert result["status"] == "completed" and len(result["results"]) == result["done"] == result["total"]
    assert result["wins"] == 0 == result["losses"]
    assert result["base_source"]["features"] == [] and len(result["source"]["features"]) == 1
    assert len(result["author_attempts"]) == 2 and all(not a["error"] for a in result["author_attempts"])
    assert {r["split"] for r in result["results"]} == {"development", "heldout", "control"}
    assert any(r["changed"] for r in result["results"]) and any(r["reused"] for r in result["results"])
    assert sum(role == "baseline" for role, msgs, seed in calls) == result["total"]
    assert sum(role == "candidate" for role, msgs, seed in calls) == sum(r["changed"] for r in result["results"])
    folder = tmp_path / result["artifact_path"]
    for kind, expected in (("base", result["base_source"]), ("variant", result["source"])):
        assert json.loads((folder / kind / "features.json").read_text("utf-8")) == expected
        assert json.loads((folder / kind / "manifest.json").read_text("utf-8"))["recipe"] == []
    assert (folder / "base" / "feature_exoskeleton.py").read_bytes() == (folder / "variant" / "feature_exoskeleton.py").read_bytes()
    assert store.settings()["revision"] == 0 and store.settings()["recipe"] == []
    prior = len(calls)
    assert finish(store, worker, local) > 0
    duplicate = feature_lab_detail(store, 2)
    assert duplicate["status"] == "duplicate" and not duplicate["results"]
    assert all(role == "designer" for role, _, _ in calls[prior:])
    assert Path(tmp_path, duplicate["artifact_path"], "variant", "features.json").is_file()


def test_failed_authoring_has_bounded_retries_and_no_baseline_or_fake_scores(tmp_path):
    store, worker, local, calls = fixture(tmp_path, broken=True)
    assert finish(store, worker, local) > 0
    detail = feature_lab_detail(store, 1)
    assert detail["status"] == "failed" and detail["source"] is None and detail["results"] == []
    assert len(calls) == 2 and all(a["error"] for a in detail["author_attempts"])
    assert feature_lab_detail(store, 999) is None


def test_inactive_source_is_repaired_once_then_saved_without_gpu_answer_trials(tmp_path):
    store, worker, local, calls = fixture(tmp_path, inactive=True)
    assert finish(store, worker, local) > 0
    result = feature_lab_detail(store, 1)
    assert result["outcome"] == "inactive" and result["done"] == result["total"] == 0
    assert result["source"] and "9 design probes" in result["summary"]
    assert all(role == "designer" for role, _, _ in calls) and len(calls) == 3
    assert "did not activate" in str(calls[-1][1])
    assert (tmp_path / result["artifact_path"] / "variant" / "features.json").is_file()


def test_activation_on_probes_only_is_reported_as_inactive_on_evaluation(tmp_path, monkeypatch):
    store, worker, local, calls = fixture(tmp_path, inactive=True)
    monkeypatch.setattr("violett.feature_lab._probe", lambda *args: ("synthetic-probe", 1, 9))
    assert finish(store, worker, local) > 0
    result = feature_lab_detail(store, 1)
    assert result["outcome"] == "inactive" and result["done"] == 12 and "Never activated" in result["summary"]
    assert all(row["reused"] for row in result["results"])


def test_pause_checkpoint_and_detect_an_edited_candidate_without_executing_it(tmp_path):
    store, worker, local, calls = fixture(tmp_path)
    infer = worker.infer

    async def pause_after_base(local, messages, phase, context, **opts):
        response = await infer(local, messages, phase, context, **opts)
        if opts["role"] == "baseline":
            worker.foreground_busy = lambda: True
        return response

    worker.infer = pause_after_base
    assert asyncio.run(run_feature_lab_batch(worker, local, store.settings()))[1] == 3
    detail = feature_lab_detail(store, 1)
    assert detail["status"] == "testing" and detail["done"] == 0
    path = tmp_path / detail["artifact_path"] / "variant" / "features.json"
    path.write_text("external edit", encoding="utf-8")
    worker.foreground_busy = lambda: False
    assert finish(store, worker, local) > 0
    assert feature_lab_detail(store, 1)["status"] == "failed" and path.read_text("utf-8") == "external edit"
    assert len(calls) == 3


def test_history_pages_remain_stable_as_new_experiments_start_and_show_inactive_pilots(tmp_path):
    store = LabStore(tmp_path / "history.sqlite3")
    store.initialize()
    insert = """INSERT INTO feature_variants
        (id,name,objective,created,updated,status,phase,base_revision,recipe,inventory,engine,base_source,base_model,
         seed,outcome,summary,done,total) VALUES (?,?,'open_actions','','','completed','Finished',0,'[]','','','{}','',
         0,'tied',?,12,12)"""
    with store.connect() as conn:
        conn.executemany(insert, [(i, "open_actions" if i == 1 else "find-ready-tasks",
                                   "The feature changed 0 of 12 inputs." if i == 1 else "Passed 8/12 checks.")
                                  for i in range(1, 32)])
        head = feature_lab_snapshot(conn)
    assert head["total"] == 31
    ids = [r["id"] for r in head["variants"]]
    assert ids == list(range(31, 25, -1))
    assert head["variants"][0]["name"] == "Find ready tasks"
    cursor = ids[-1]
    while cursor is not None:
        page = feature_lab_page(store, before=cursor)
        ids.extend(row["id"] for row in page["variants"])
        cursor = page["next_before"]
        if len(ids) == 18:
            with store.connect() as conn:
                conn.execute(insert, (32, "Later feature", "Passed 6/12 checks."))
    assert ids == list(range(31, 0, -1))
    assert feature_lab_page(store, before=1) == {"variants": [], "next_before": None}
    detail = feature_lab_detail(store, 1)
    assert detail["outcome"] == "inactive" and "12 test conversations" in detail["summary"]
    assert detail["name"] != "open_actions"
    with store.connect() as conn:
        original = conn.execute("SELECT name,outcome FROM feature_variants WHERE id=1").fetchone()
    assert tuple(original) == ("open_actions", "tied")
