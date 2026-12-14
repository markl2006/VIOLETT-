import json
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

import pytest

from violett import discovery_store
from violett.evolution_store import SCHEMA, LabStore, ReviewError


@pytest.fixture
def store(tmp_path):
    lab = LabStore(tmp_path / "lab.sqlite3")
    lab.initialize()
    lab.enable(True)
    assert lab.claim("first")
    lab.phase("first", "Discovery · choosing an experiment", 0)
    return lab


def finish(lab, cycle, recipe=("discovery.ledger",), *, survives=True, proposal=True, losses=0, saturated=False):
    checkpoint = {"done": 5, "total": 5, "name": "Ledger clone", "recipe": list(recipe), "observations": []}
    assert lab.save_discovery("first", 0, cycle["id"], checkpoint)
    result = {
        "name": "Ledger clone", "skill": cycle["campaign"]["skill"], "challenge": cycle["campaign"]["title"],
        "hypothesis": "Separate running totals.",
        "recipe": list(recipe), "parent_name": None, "wins": 2, "losses": losses,
        "heldout_wins": int(survives), "control_losses": 0, "pair_count": 2, "candidate_passed": 2,
        "baseline_passed": 0, "survives": survives, "proposal": proposal,
        "protocol_version": 4, "material_key": recipe[-1], "campaign_id": cycle["campaign"]["id"],
        "campaign_saturated": saturated, "saturation_reason": "All available mechanisms were tested." if saturated else "",
        "campaign_win": proposal and not losses,
        "objective_summary": "Two correct exact totals.", "paired_results": [{"answer": "paired evidence here"}],
    }
    assert lab.finish_discovery("first", 0, cycle["id"], result)
    assert not lab.finish_discovery("first", 0, cycle["id"], result)


def test_restart_resumes_same_cycle_after_foreground_or_lease_loss(store):
    current = store.start_discovery("first", 0, "local")
    index = current["id"]
    checkpoint = {"done": 2, "total": 5, "name": "Running totals", "hypothesis": "Test follow-up corrections.",
                  "observations": [{"answer": "E6"}]}
    assert store.save_discovery("first", 0, index, checkpoint)
    snapshot = store.snapshot()
    assert snapshot["objective"]["title"] == current["campaign"]["title"]
    assert snapshot["discovery"]["active"]["name"] == checkpoint["name"]
    assert snapshot["discovery"]["active"]["working"]
    store.release("first", "Waiting for conversation to finish", 0)
    assert not store.save_discovery("first", 0, index, {**checkpoint, "done": 3})
    assert store.snapshot()["objective"]["status"] == "waiting"
    assert not store.snapshot()["discovery"]["active"]["working"]
    restarted = LabStore(store.path)
    restarted.initialize()
    assert restarted.claim("second")
    loaded = restarted.start_discovery("second", 0, "local")
    assert loaded["id"] == index and loaded["checkpoint"] == checkpoint
    assert not restarted.save_discovery("first", 0, index, checkpoint)
    assert not restarted.save_discovery("second", 0, index, {**checkpoint, "done": 1})
    restarted.enqueue_learning("feedback", {"prompt": "test"})
    restarted.take_learning()
    restarted.phase("second", "Studying material for live Violett", 0)
    snapshot = restarted.snapshot()
    assert snapshot["objective"]["title"] == "Investigate a flagged reply"
    assert not snapshot["discovery"]["active"]["working"]


def test_shortlisting_dedup_review_and_rollback_are_durable(store):
    first = store.start_discovery("first", 0, "local")
    finish(store, first)
    copy = store.start_discovery("first", 0, "local")
    assert copy["campaign"]["id"] != first["campaign"]["id"]
    assert copy["campaign"]["title"] != first["campaign"]["title"]
    assert copy["parent"] is None
    finish(store, copy)
    assert store.settings()["recipe"] == []
    details = store.snapshot()["discovery"]
    assert [c["id"] for c in details["proposals"]] == [first["id"]]
    assert len(details["shortlist"]) == 1 and details["totals"] == {"cycles": 2, "replies": 10}
    store.review("reject", f"discovery-{first['id']}")
    finish(store, store.start_discovery("first", 0, "local"))
    assert store.snapshot()["discovery"]["proposals"] == []
    with pytest.raises(ReviewError):
        store.review("approve", f"discovery-{first['id']}")
    new = store.start_discovery("first", 0, "local")
    finish(store, new, recipe=("discovery.filter",))
    interrupted = store.start_discovery("first", 0, "local")
    store.review("approve", f"discovery-{new['id']}")
    assert store.discovery_detail(interrupted["id"])["status"] == "superseded"
    assert store.settings()["recipe"] == ["discovery.filter"]
    assert not store.save_discovery("first", 0, interrupted["id"], {"done": 3})
    store.review("rollback")
    assert store.settings()["recipe"] == []
    assert store.discovery_detail(new["id"])["paired_results"]


def test_model_changes_retire_active_checkpoints_and_isolate_proposals(store):
    accepted = store.start_discovery("first", 0, "model A")
    finish(store, accepted)
    active = store.start_discovery("first", 0, "model A")
    new = store.start_discovery("first", 0, "model B")
    assert new["checkpoint"] is None and new["parent"] is None
    assert new["sequence"] == active["sequence"] + 1
    assert store.discovery_detail(active["id"])["status"] == "interrupted"
    assert not store.snapshot()["discovery"]["proposals"]
    with pytest.raises(ReviewError):
        store.review("approve", f"discovery-{accepted['id']}")


def test_new_counterexample_withdraws_identical_policy_and_blocks_stale_approval(store):
    original = store.start_discovery("first", 0, "local")
    finish(store, original)
    failed = store.start_discovery("first", 0, "local")
    finish(store, failed, survives=False, proposal=False, losses=1)
    assert store.discovery_detail(original["id"])["superseded_by"] == failed["id"]
    assert store.discovery_detail(original["id"])["status"] == "withdrawn"
    with pytest.raises(ReviewError):
        store.review("approve", f"discovery-{original['id']}")
    finish(store, store.start_discovery("first", 0, "local"))
    assert not store.snapshot()["discovery"]["shortlist"]
    assert not store.snapshot()["discovery"]["proposals"]


def test_archive_keeps_summaries_selected_evidence_and_recent_inference_counts(store, monkeypatch):
    monkeypatch.setattr(discovery_store, "DETAIL_CYCLES", 2)
    accepted = store.start_discovery("first", 0, "local")
    finish(store, accepted)
    old = store.start_discovery("first", 0, "local")
    finish(store, old, recipe=("discovery.filter",), survives=False, proposal=False, losses=1)
    data = {"discovery_id": old["id"], "tokens": 4, "duration_ms": 18}
    with store.connect() as conn:
        conn.execute("INSERT INTO events(time,kind,message,data) VALUES ('2001-01-01','inference','old',?)",
                     (json.dumps(data),))
    store.event("inference", "recent", data)
    for _ in range(7):
        finish(store, store.start_discovery("first", 0, "local"), survives=False, proposal=False)
    snapshot = store.snapshot()
    assert len(snapshot["discovery"]["recent"]) == 6
    assert snapshot["discovery"]["totals"]["cycles"] == 9
    assert snapshot["recent_work"]["calls"] == 1
    assert "paired evidence here" not in json.dumps(snapshot["discovery"])
    assert store.discovery_detail(old["id"])["objective_summary"]
    assert store.discovery_detail(old["id"])["paired_results"] == []
    assert store.discovery_detail(accepted["id"])["paired_results"]
    best = snapshot["discovery"]["campaign"]["best"]
    assert best["id"] < snapshot["discovery"]["recent"][-1]["id"]
    assert store.discovery_detail(best["id"])["paired_results"]
    assert not any(json.loads(line)["message"] == "old" for line in store.journal())


def test_startup_clears_old_exhaustion_timer_only(store):
    store.release("first", "All planned tests complete", 3600)
    store.initialize()
    assert store.settings()["next_at"] == 0
    assert store.claim("second")
    store.release("second", "Waiting for GPU headroom", 120)
    store.initialize()
    assert not store.claim("third")


def test_campaign_stays_focused_through_stall_and_rotates_only_after_win(store):
    first = store.start_discovery("first", 0, "local", [{"skill": "action_grounding", "count": 2, "source": "reply flag"}])
    focus = first["campaign"]
    assert focus["skill"] == "action_grounding"
    assert "2 recent flagged replies" in focus["reason"] and focus["benefit"]
    assert store.has_active_campaign(0)
    for index in range(1, 14):
        cycle = store.start_discovery("first", 0, "local", [{"skill": "project_recall", "count": 99}])
        assert cycle["campaign"]["id"] == focus["id"]
        assert cycle["campaign"]["title"] == focus["title"]
        assert cycle["campaign"]["attempt"] == index
        assert cycle["campaign"]["attempts"] == index - 1
        assert len(cycle["campaign"]["tried_recipes"]) == index - 1
        assert cycle["parent"] is None
        finish(store, cycle, recipe=(f"method-{index}",), survives=False, proposal=False)
    dashboard = store.snapshot()["discovery"]
    current = dashboard["campaign"]
    assert current["attempts"] == 13 and current["calls"] == 65 and current["stalled"]
    assert current["status"] == "active" and current["winner_id"] is None and current["blocker"]
    assert [item["attempt"] for item in current["recent_attempts"]] == list(range(13, 7, -1))
    assert current["best"]["campaign_id"] == current["id"]
    assert "tried_recipes" not in current

    win = store.start_discovery("first", 0, "local")
    finish(store, win, recipe=("winning-method",))
    settled = store.snapshot()["discovery"]
    assert settled["campaign"]["status"] == "won" and store.has_active_campaign(0)
    assert settled["campaign"]["winner_id"] == settled["proposals"][0]["id"] == win["id"]
    assert store.settings()["recipe"] == []
    following = store.start_discovery("first", 0, "local")
    assert following["campaign"]["title"] != focus["title"]
    assert following["campaign"]["attempts"] == 0
    assert store.snapshot()["discovery"]["previous_campaign"]["winner"]["id"] == win["id"]


def test_migration_archives_synthetic_trials_and_stale_proposals_once_without_discarding_evidence(tmp_path):
    path = tmp_path / "old.sqlite3"
    with sqlite3.connect(path) as conn:
        conn.executescript(SCHEMA + discovery_store.DISCOVERY_SCHEMA)
        conn.execute("INSERT INTO discovery_cycles(revision,sequence,model,created,updated,status,checkpoint) "
                     "VALUES(0,1,'legacy','older','older','testing',?)", (json.dumps({"done": 3}),))
        evidence = json.dumps([{"case": "old price test", "baseline_passed": False}])
        conn.execute("INSERT INTO discovery_cycles(revision,sequence,model,created,updated,status,summary,evidence,retained) "
                     "VALUES(0,2,'legacy','older','older','proposal',?,?,1)", (json.dumps({"name": "Old proposal"}), evidence))
    lab = LabStore(path)
    gate = Barrier(2)
    def boot():
        gate.wait()
        LabStore(path).initialize()

    with ThreadPoolExecutor(max_workers=2) as workers:
        starts = [workers.submit(boot) for _ in range(2)]
        for started in starts:
            started.result(timeout=10)
    with lab.connect() as conn:
        columns = [c["name"] for c in conn.execute("PRAGMA table_info(discovery_cycles)")]
        assert columns.count("campaign_id") == columns.count("attempt") == 1
    lab.enable(True)
    assert lab.claim("worker")
    before = lab.snapshot()["discovery"]
    assert before["archived_proposal_count"] == 1 and not before["proposals"]
    archived = before["archived_proposals"][0]
    assert archived["archive_reason"] and archived["status"] == "archived"
    assert lab.discovery_detail(2)["paired_results"] == json.loads(evidence)
    with lab.connect() as conn:
        assert json.loads(conn.execute("SELECT checkpoint FROM discovery_cycles WHERE id=1").fetchone()[0]) == {"done": 3}
        assert conn.execute("SELECT COUNT(*) FROM events WHERE kind='discovery'").fetchone()[0] == 2
    with pytest.raises(ReviewError):
        lab.review("approve", "discovery-2")
    result = {
        "skill": "arithmetic", "challenge": "Count unreserved items", "name": "Old branch",
        "survives": True, "proposal": False, "recipe": ["discovery.ledger"], "wins": 1, "losses": 0,
        "heldout_wins": 1, "objective_summary": "Old result.",
        "paired_results": [{"skill": "arithmetic", "case": "Count unreserved items", "group": "heldout",
                            "baseline_passed": False}],
    }
    new = lab.start_discovery("worker", 0, "legacy")
    assert new["campaign"]["skill"] == "project_recall" and new["campaign"]["attempts"] == 0
    assert new["parent"] is None and new["checkpoint"] is None
    # A stray legacy result cannot win the new objective or count toward the previous cycle.
    assert lab.finish_discovery("worker", 0, new["id"], {**result, "proposal": True})
    view = lab.snapshot()["discovery"]
    assert view["campaign"]["status"] == "active" and view["campaign"]["best"] is None
    assert "protocol" in view["campaign"]["blocker"] and view["proposals"] == []


def test_partial_gain_becomes_parent_for_distinct_trials_and_repeats_only_against_live(store):
    from violett.inference_variants import EVIDENCE, REVISE
    capabilities = [EVIDENCE.key, REVISE.key]
    take = lambda: store.start_discovery("first", 0, "local", capabilities=capabilities)
    first = take()
    assert first["campaign"]["planned_key"] == EVIDENCE.key
    finish(store, first, (EVIDENCE.key,), proposal=False)
    second = take()
    assert second["campaign"]["id"] == first["campaign"]["id"]
    assert second["campaign"]["planned_key"] == REVISE.key and second["parent"]["id"] == first["id"]
    finish(store, second, (REVISE.key,), survives=False, proposal=False, losses=1)
    repeat = take()
    assert repeat["campaign"]["planned_key"] == EVIDENCE.key and repeat["parent"] is None
    assert repeat["campaign"]["parent_id"] == first["id"]
    assert take()["id"] == repeat["id"]
    finish(store, repeat, (EVIDENCE.key,), survives=False, proposal=False)
    next_job = take()
    assert next_job["campaign"]["id"] != first["campaign"]["id"]
    assert first["campaign"]["id"] in {c["id"] for c in store.snapshot()["discovery"]["parked_campaigns"]}
    assert next_job["campaign"]["planned_key"] != REVISE.key


def test_parked_tasks_spend_no_further_calls_and_only_new_matched_feedback_reopens_them(store):
    from violett.inference_variants import EVIDENCE
    def take(signals=()):
        return store.start_discovery("first", 0, "local", list(signals), [EVIDENCE.key])

    initial = {"skill": "turn_continuity", "source": "reply flag", "count": 1, "latest_flag": 23}
    ids = set()
    for _ in range(9):
        cycle = take([initial])
        ids.add(cycle["campaign"]["id"])
        finish(store, cycle, (EVIDENCE.key,), proposal=False, survives=False, saturated=True)
    assert len(ids) == 9
    assert take([initial])["waiting"]
    assert take([initial])["waiting"]
    totals = store.snapshot()["discovery"]["totals"]
    assert totals["cycles"] == 9
    new = take([{**initial, "latest_flag": 31}])
    assert new["campaign"]["id"] in ids and new["campaign"]["skill"] == "turn_continuity"
    assert new["campaign"]["attempt"] == 2 and new["campaign"]["material_attempts"] == []


def test_disappearing_capability_or_reference_retires_partial_cycle(store):
    from violett.inference_variants import ALTERNATE_WEIGHTS, EVIDENCE
    both = [ALTERNATE_WEIGHTS.key, EVIDENCE.key]
    first = store.start_discovery("first", 0, "local", capabilities=both)
    second = store.start_discovery("first", 0, "local", capabilities=[EVIDENCE.key])
    assert first["id"] != second["id"]
    assert store.discovery_detail(first["id"])["archive_reason"]
    finish(store, second, (EVIDENCE.key,), proposal=False)
    third = store.start_discovery("first", 0, "local", capabilities=both)
    assert third["parent"]["id"] == second["id"] and third["campaign"]["planned_key"] == ALTERNATE_WEIGHTS.key
    fresh = store.start_discovery("first", 0, "local", capabilities=[ALTERNATE_WEIGHTS.key])
    assert fresh["id"] != third["id"] and fresh["parent"] is None
    assert store.discovery_detail(third["id"])["status"] == "interrupted"


def test_grader_revision_keeps_old_evidence_and_releases_prior_win_and_loss(store):
    from violett.inference_variants import EVIDENCE
    first = store.start_discovery("first", 0, "local", capabilities=[EVIDENCE.key])
    finish(store, first, (EVIDENCE.key,), survives=False, proposal=False, losses=1)
    with store.connect() as conn:
        conn.execute("UPDATE discovery_cycles SET benchmark_version=1")
        conn.execute("UPDATE discovery_campaigns SET benchmark_version=1")
    store.initialize()
    historical = store.discovery_detail(first["id"])
    assert historical["status"] == "archived" and historical["paired_results"]
    assert "paraphrases" in historical["archive_reason"]
    next_cycle = store.start_discovery("first", 0, "local", capabilities=[EVIDENCE.key])
    assert next_cycle["campaign"]["id"] != first["campaign"]["id"]
    assert next_cycle["campaign"]["title"] == first["campaign"]["title"]
    assert next_cycle["campaign"]["planned_key"] == EVIDENCE.key
    assert next_cycle["campaign"]["material_attempts"] == []
    finish(store, next_cycle, (EVIDENCE.key,))
    assert store.snapshot()["discovery"]["proposals"][0]["id"] == next_cycle["id"]
