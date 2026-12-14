import pytest

from violett import tournament_protocol as protocol
from violett.evolution_store import LabStore
from violett.inference_variants import EVIDENCE, INFERENCE_VARIANTS


@pytest.fixture
def store(tmp_path):
    lab = LabStore(tmp_path / "lab.sqlite")
    lab.initialize()
    lab.enable(True)
    assert lab.claim("worker")
    return lab


def answer(text, case=None, changed=False):
    route = EVIDENCE.key + "." + case["skill"] if changed and case["skill"] in protocol.FACETS else "direct"
    return {"reply": text, "route": route, "model": "test.gguf", "prep_used": changed,
            "tokens": 3, "duration_ms": 7, "calls": 2 if changed else 1}


def one_candidate(base, capabilities):
    return [{"id": "A", "name": "A", "rationale": "Test every facet.", "recipe": [EVIDENCE.key + "." + skill for skill in protocol.FACETS]}]


def test_interleaves_many_candidates_checkpoint_and_cache_under_lease(store):
    cap = list(INFERENCE_VARIANTS)
    work = store.next_tournament("worker", 0, "q.gguf", cap)
    assert store.save_tournament_preparation("worker", 0, work, "baseline", {"draft": "generated only"})
    restarted = LabStore(store.path)
    restarted.initialize()
    assert restarted.next_tournament("worker", 0, "q.gguf", cap)["preparation"]["baseline"]["draft"] == "generated only"
    result = answer("hello")
    assert not store.save_tournament_answer("someone else", 0, work, "baseline", result)
    assert store.save_tournament_answer("worker", 0, work, "baseline", result, "real-key")
    assert store.save_tournament_answer("worker", 0, work, "baseline", result, "real-key")
    assert store.tournament_cached_answer(work, "real-key") == result
    assert store.save_tournament_answer("worker", 0, work, "candidate", result, "real-key", reused=True)
    assert not store.save_tournament_answer("worker", 0, work, "candidate", result)
    next_work = store.next_tournament("worker", 0, "q.gguf", cap)
    assert work["case"] == next_work["case"] and work["candidate_id"] != next_work["candidate_id"]
    assert next_work["baseline"]["reply"] == result["reply"]
    assert next_work["preparation"] == {}
    panel = store.snapshot()["tournament"]
    assert panel["counts"]["competing"] == 18 and panel["counts"]["queued"] == panel["counts"]["total"] - 18
    assert panel["progress"]["done"] == 1
    detail = store.tournament_candidate(work["id"], work["candidate_id"])
    assert detail["stages"][0]["comparisons"][0]["candidate"]["reply"] == "hello"
    assert detail["stages"][0]["comparisons"][0]["candidate"]["reused"]
    assert not detail["stages"][0]["comparisons"][0]["baseline"]["reused"]
    store.enable(False)
    assert not store.save_tournament_answer("worker", 0, next_work, "candidate", result)


def test_every_stage_required_auto_version_rollback_and_veto(store, monkeypatch):
    monkeypatch.setattr(protocol, "candidate_lineup", one_candidate)
    cap = list(INFERENCE_VARIANTS)
    progress = []
    while (work := store.next_tournament("worker", 0, "q.gguf", cap)) is not None:
        case = work["case"]
        # Both sides pass controls. Every genuine, exercised candidate change passes its skill.
        live = answer(case["expected"] if case["group"] == "control" else "I don't know.")
        changed = answer(case["expected"], case, changed=True)
        assert store.save_tournament_answer("worker", 0, work, "baseline", live)
        assert store.save_tournament_answer("worker", 0, work, "candidate", changed)
        progress.append((work["stage"],work["case"]["id"]))
        assert len(progress) <= 101
    assert len(progress) == 101
    assert store.settings()["recipe"] == one_candidate([], [])[0]["recipe"]
    view = store.snapshot()["tournament"]
    installed, = view["versions"]
    assert (installed["kind"], installed["revision"], installed["previous_revision"]) == ("automatic", 1, 0)
    assert set(installed["evidence"]) == set(protocol.STAGES) and installed["candidate_id"] == "A"
    assert store.tournament_candidate(installed["run_id"], "A")["stages"][-1]["summary"]["qualified"]
    store.review("rollback")
    assert store.settings()["recipe"] == [] and store.settings()["revision"] == 2
    assert store.snapshot()["tournament"]["versions"][0]["kind"] == "rollback"
    assert store.next_tournament("worker", 2, "q.gguf", cap)["waiting"]


def test_exhausted_goal_wakes_on_new_evidence_and_never_consumes_incomplete_scores(store, monkeypatch):
    monkeypatch.setattr(protocol, "candidate_lineup", one_candidate)
    cap = list(INFERENCE_VARIANTS)
    phases = {}
    for index in range(42):
        work = store.next_tournament("worker", 0, "q.gguf", cap)
        phases.setdefault(work["id"], set()).add(work["case"]["question"])
        if index == 21:
            panel = store.snapshot()["tournament"]
            assert panel["kind"] == "recheck" and panel["prior_count"] == 1
            assert panel["parent_run_id"] == next(iter(phases))
        live = answer("same answer")
        assert store.save_tournament_answer("worker", 0, work, "baseline", live)
        assert store.save_tournament_answer("worker", 0, work, "candidate", live)
    assert store.next_tournament("worker", 0, "q.gguf", cap)["waiting"]
    panel = store.snapshot()["tournament"]
    assert panel["status"] == "exhausted" and panel["counts"]["retired"] == 1
    first, second = phases.values()
    assert first.isdisjoint(second)
    for _ in range(4):
        assert store.next_tournament("worker", 0, "q.gguf", cap)["waiting"]
    assert "None sustained" in panel["reason"]
    assert not store.snapshot()["can_rollback"]
    reopened = store.next_tournament("worker", 0, "q.gguf", cap, feedback_marker=4)
    assert reopened["id"] != panel["run_id"] and reopened["case"] != work["case"]
    assert not store.save_tournament_answer("worker", 0, work, "candidate", live)


def test_a_recheck_win_requires_two_further_fresh_panels_before_installation(store, monkeypatch):
    monkeypatch.setattr(protocol, "candidate_lineup", one_candidate)
    seen, runs = {}, []
    for index in range(21 + 101):
        work = store.next_tournament("worker", 0, "q.gguf", list(INFERENCE_VARIANTS))
        if work["id"] not in runs:
            runs.append(work["id"])
        seen.setdefault((work["id"],work["stage"]), set()).add(work["case"]["question"])
        case = work["case"]
        live = answer(case["expected"] if case["group"] == "control" else "Unknown.")
        candidate = live if len(runs) == 1 else answer(case["expected"], case, changed=True)
        assert store.save_tournament_answer("worker", 0, work, "baseline", live)
        assert store.save_tournament_answer("worker", 0, work, "candidate", candidate)
        if index < 121:
            assert store.settings()["revision"] == 0
    assert len(runs) == 2
    assert tuple(map(len, seen.values())) == (21,21,40,40)
    assert len(set.union(*seen.values())) == 122
    installed, = store.snapshot()["tournament"]["versions"]
    assert installed["run_id"] == runs[1] and installed["kind"] == "automatic"
    assert store.tournament_candidate(runs[0], "A")["stages"][0]["summary"]["qualified"] is False


def test_recheck_is_bounded_and_prefers_preserving_live_successes(store, monkeypatch):
    cap = list(INFERENCE_VARIANTS)
    lineup = protocol.candidate_lineup([], cap)[:10]
    monkeypatch.setattr(protocol, "candidate_lineup", lambda *_: lineup)
    costly_loser = lineup[0]["id"]
    for _ in range(21 * len(lineup)):
        work = store.next_tournament("worker", 0, "q.gguf", cap)
        case = work["case"]
        live = answer(case["expected"])
        if work["baseline"] is None:
            assert store.save_tournament_answer("worker", 0, work, "baseline", live)
        reply = answer("Unknown.") if work["candidate_id"] == costly_loser else live
        assert store.save_tournament_answer("worker", 0, work, "candidate", reply)
    panel = store.snapshot()["tournament"]
    assert panel["kind"] == "recheck" and panel["prior_count"] == 10
    assert panel["counts"]["total"] == 8 and panel["parent_run_id"] == work["id"]
    assert costly_loser not in {c["id"] for c in panel["challengers"]}
    assert store.tournament_candidate(work["id"],costly_loser)["stages"][0]["summary"]["losses"] > 0


def test_upgrade_preserves_a_pilot_run_and_uses_the_new_protocol_for_fresh_panels(tmp_path):
    import sqlite3
    from violett.tournament_store import TOURNAMENT_SCHEMA

    path = tmp_path / "pilot.sqlite"
    old_schema = TOURNAMENT_SCHEMA.replace(", parent_run_id INTEGER, prior_count INTEGER NOT NULL DEFAULT 0", "")
    db = sqlite3.connect(path)
    try:
        db.executescript(old_schema)
        db.execute("INSERT INTO tournament_runs VALUES(1,0,'pilot.gguf','1:2','[]',0,'[]','exhausted',"
                   "'screen',1,'Original outcome','then','then')")
        db.commit()
    finally:
        db.close()
    store = LabStore(path)
    store.initialize()
    store.initialize()
    store.enable(True)
    assert store.claim("worker")
    work = store.next_tournament("worker",0,"pilot.gguf",list(INFERENCE_VARIANTS))
    assert work["id"] != 1
    with store.connect() as db:
        pilot, current = db.execute("SELECT * FROM tournament_runs ORDER BY id").fetchall()
    assert pilot["reason"] == "Original outcome" and pilot["status"] == "superseded"
    assert current["protocol"].startswith("2:") and current["parent_run_id"] is None


def test_two_cohorts_share_screen_and_confirm_on_disjoint_panels(store, monkeypatch):
    from violett import tournament_store
    from violett.inference_variants import REVISE

    monkeypatch.setattr(tournament_store, "COHORT_SIZE", 1)
    candidates = one_candidate([], []) + [{"id": "B", "name": "B", "rationale": "Check the answer.",
                                           "recipe": [REVISE.key + "." + skill for skill in protocol.FACETS]}]
    monkeypatch.setattr(protocol, "candidate_lineup", lambda *args: candidates)
    questions, visited = {}, []
    while (work := store.next_tournament("worker", 0, "q.gguf", list(INFERENCE_VARIANTS))):
        stage, case, cohort = work["stage"], work["case"], work["cohort"]
        assert not work.get("waiting")
        questions.setdefault((cohort, stage), set()).add(case["question"])
        if work["baseline"] is None:
            assert store.save_tournament_answer("worker", 0, work, "baseline",
                                                answer(case["expected"] if case["group"] == "control" else "unknown"))
        elif cohort == 2 and stage == "screen":
            assert work["baseline"]["reference_for"] != work["candidate_id"]
        changed = answer(case["expected"], case, changed=True)
        if cohort == 1 and stage == "final":
            changed["reply"] = "unknown"
        assert store.save_tournament_answer("worker", 0, work, "candidate", changed)
        visited.append((work["id"], work["candidate_id"]))
    assert questions[1,"screen"] == questions[2,"screen"]
    for stage in ("semifinal","final"):
        assert questions[1,stage].isdisjoint(questions[2,stage])
        assert questions[2,stage].isdisjoint(questions[1,"screen"])
    run_id, winner = visited[-1]
    detail = store.tournament_candidate(run_id, winner)
    for panel in detail["stages"]:
        assert {p["question"] for p in panel["comparisons"]} == questions[2,panel["stage"]]
        if panel["stage"] == "screen":
            assert all(p["baseline"]["reused"] for p in panel["comparisons"])
