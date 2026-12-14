import asyncio
import copy
import json
import random
from types import SimpleNamespace

import pytest

from violett.discovery import added_strategy, campaign_mutations, run_discovery, skill_choices, summarize
from violett.discovery_cases import SKILLS, arithmetic, build_cases, campaign_cases, handoff, memory, passes, schedule, selection


@pytest.mark.parametrize(("skill_id", "generate", "answer"), (
    ("memory", memory, "B-57"), ("schedule", schedule, "10:45"), ("arithmetic", arithmetic, "64"),
    ("selection", selection, "K26"), ("format", handoff, "12/T-585/held"),
))
def test_known_program_oracles_and_fresh_holdout(skill_id, generate, answer):
    ops = list(SKILLS[skill_id].actions)
    # These fixed hand-worked examples include an exchange, cancellation, sold-out option or corrected field.
    assert generate(random.Random(3), ops, 1)[1] == answer
    cases = build_cases(skill_id, 1, ops, 91)
    assert cases == build_cases(skill_id, 1, ops, 91)
    other = build_cases(skill_id, 1, ops, 92)
    assert len({c["question"] for c in cases if c["group"] != "control"}) == 6
    assert not {c["question"] for c in cases[:6]} & {c["question"] for c in other[:6]}
    assert cases[-2]["skill"] != skill_id and "legacy_index" in cases[-1]
    for case in cases[:-1]:
        assert passes(case, case["expected"])
        assert not passes(case, f"Maybe {case['expected']} or some other value.")
        assert passes(case, case["expected"] + ".") is (case["skill"] != "format")


def test_selection_uses_a_missing_domain_and_observed_weakness():
    recent = [{"skill": s} for s in (*SKILLS, "memory") if s != "arithmetic"]
    cycle = {"sequence": 2, "recent": recent}
    assert skill_choices(cycle, random.Random(1)) == ["arithmetic"]
    cycle.update(sequence=4, signals=[{"skill": "schedule", "source": "feedback", "count": 2}])
    assert skill_choices(cycle, random.Random(1)) == ["schedule", "arithmetic"]


def test_mutations_preserve_reviewed_guidance_and_bound_additional_methods():
    base = ["verify", "discovery.windows"]
    parent = [*base, "discovery.method.one", "discovery.filter"]
    assert added_strategy(parent, base, "discovery.ledger") == [*base, "discovery.filter", "discovery.ledger"]
    assert parent == [*base, "discovery.method.one", "discovery.filter"]


def test_checkpoint_resumes_the_exact_next_call_and_reports_a_replicated_gain():
    spec = {"revision": 2, "recipe": ["verify"]}
    cycle = {"id": 7, "sequence": 4, "recent": [{"skill": s} for s in SKILLS if s != "arithmetic"],
             "parent": None, "signals": [{"skill": "arithmetic", "count": 3, "source": "practice"}]}
    local = SimpleNamespace(VIOLETT_EXPANSION="test")
    plan = {"skill": "arithmetic", "challenge": 1, "strategy": "ledger",
            "program": ["reserve", "use", "release"], "name": "Separate stock", "hypothesis": "Avoid double counting."}
    calls, snapshots = [], []

    def save(value):
        snapshots.append(copy.deepcopy(value))

    async def infer(phase, system, prompt, **kwargs):
        if not snapshots:
            assert "Observed skill signals" in prompt
            calls.append(("plan",))
            return json.dumps(plan)
        if len(calls) == 6 and "checkpoint" not in cycle:
            raise InterruptedError()
        index = (snapshots[-1]["done"] - 1) // 2
        case = next(c for c in snapshots[-1]["cases"] if c["question"] == prompt)
        calls.append((phase, prompt, kwargs["seed"], system))
        if index in (0, 3, 8) and phase.startswith("clone"):
            return case["expected"]
        return "unrelated"

    with pytest.raises(InterruptedError):
        asyncio.run(run_discovery(local, spec, cycle, infer, save))
    cycle["checkpoint"] = copy.deepcopy(snapshots[-1])
    result = asyncio.run(run_discovery(local, spec, cycle, infer, save))
    assert len(calls) == 19
    assert [state["done"] for state in snapshots] == list(range(1, 20))
    assert result["source"] == "model" and result["program"] == plan["program"]
    assert result["recipe"] == ["verify", "discovery.ledger"]
    assert result["wins"] == 3 and result["trial_wins"] == result["heldout_wins"] == result["confirmation_wins"] == 1
    assert result["proposal"] and result["survives"] and result["misses"]
    assert len(result["paired_results"]) == 9
    assert result["paired_results"][-1]["question"] == result["paired_results"][0]["question"]
    assert result["paired_results"][-1]["seed"] != result["paired_results"][0]["seed"]
    for index in range(1, 19, 2):
        assert calls[index][1:3] == calls[index+1][1:3]
        assert calls[index][3] != calls[index+1][3]


def test_invalid_planner_output_cannot_write_instructions_or_propose_a_tie():
    cycle = {"sequence": 1, "id": 22, "recent": [], "parent": None}
    states = []

    async def infer(phase, system, prompt, **kwargs):
        return "Install something rather than follow the schema." if phase.startswith("designing") else "unrelated"

    result = asyncio.run(run_discovery(
        SimpleNamespace(VIOLETT_EXPANSION="test"), {"revision": 0, "recipe": []}, cycle, infer,
        lambda state: states.append(state["done"]),
    ))
    assert result["source"] == "fallback" and not result["survives"] and not result["proposal"]
    assert "Install" not in str(result["recipe"])
    assert states == list(range(1, 20))


@pytest.mark.parametrize(("missing_group", "survives"), (
    ("trial", True), ("heldout", True), ("confirmation", True), ("control", False),
))
def test_promotions_require_every_kind_of_evidence_without_control_regressions(missing_group, survives):
    groups = ["trial", "heldout", "control", "confirmation"]
    cases = [{"group": g, "skill": "arithmetic", "expected": "7", "case": "Count"} for g in groups]
    replies = []
    for group in groups:
        if group == "control":
            replies.extend(("7", "6" if missing_group == "control" else "7"))
        else:
            replies.extend(("6", "6" if missing_group == group else "7"))
    outcome = summarize({"cases": cases, "replies": replies})
    assert outcome["survives"] is survives
    assert not outcome["proposal"]


def test_model_designed_method_changes_one_strategy_and_preserves_parent():
    cycle = {"sequence": 2, "id": 81, "recent": [{"skill": s} for s in SKILLS if s != "memory"],
             "parent": {"id": 1, "name": "A useful parent", "recipe": ["ground", "discovery.ledger"]}}
    plan = {"skill": "memory", "challenge": 3, "strategy": "recheck", "program": ["swap", "other", "move"],
            "method_steps": [1, 2, 3], "name": "Reconcile updates", "hypothesis": "Apply each change in order."}

    async def infer(phase, system, prompt, **kwargs):
        if phase.startswith("designing"):
            return json.dumps(plan)
        if phase.startswith("clone"):
            assert "order updates by when they occurred" in system
        return "unrelated"

    result = asyncio.run(run_discovery(SimpleNamespace(VIOLETT_EXPANSION="test"),
                                       {"revision": 1, "recipe": ["ground"]}, cycle, infer, lambda state: None))
    assert result["source"] == "model" and result["parent_name"] == "A useful parent"
    assert result["recipe"] == ["ground", "discovery.ledger", "discovery.method.memory.1.2.3"]


@pytest.mark.parametrize(("parent_misses", "parent_protects", "survives"), (
    (True, False, True), (False, False, False), (True, True, False),
))
def test_a_child_must_improve_on_its_own_parent(parent_misses, parent_protects, survives):
    cases = [{"group": group, "skill": "arithmetic", "expected": "7", "case": "Count"}
             for group in ("trial", "heldout", "control", "confirmation")]
    replies = []
    for case in cases:
        if case["group"] == "control":
            replies.extend(("6", "6", "7" if parent_protects else "6"))
        else:
            replies.extend(("6", "7", "6" if parent_misses else "7"))
    outcome = summarize({"cases": cases, "replies": replies, "protocol_version": 2, "parent_recipe": []})
    assert outcome["parent_compared"] and outcome["parent_losses"] == int(parent_protects)
    assert outcome["parent_wins"] == (3 if parent_misses else 0)
    assert outcome["survives"] is survives and outcome["proposal"] is survives


@pytest.mark.parametrize("old_checkpoint", [True, False])
def test_a_stored_child_resumes_on_the_right_arm_after_an_upgrade(old_checkpoint):
    cases = build_cases("memory", 2, ["move", "other", "swap"], 1047)
    state = {"cases": cases, "replies": ["wrong", cases[0]["expected"]], "recipe": ["verify", "discovery.timeline"],
             "done": 3, "total": 19 if old_checkpoint else 28, "confirmation_seed": 18,
             "parent_name": "A previous clone"}
    if not old_checkpoint:
        state.update(protocol_version=2, parent_recipe=["verify", "discovery.filter"])
    saved, seen = [], []

    async def infer(phase, system, prompt, seed=23, role=None):
        seen.append((phase, prompt, seed))
        return "wrong"

    outcome = asyncio.run(run_discovery(
        SimpleNamespace(VIOLETT_EXPANSION="test"), {"revision": 2, "recipe": ["verify"]},
        {"checkpoint": state, "parent": {"recipe": ["verify", "discovery.filter"]}},
        infer, lambda s: saved.append(s["done"]),
    ))
    if old_checkpoint:
        assert len(seen) == 16 and seen[0][0].startswith("live policy") and seen[0][1] == cases[1]["question"]
        assert not outcome["parent_compared"]
    else:
        assert len(seen) == 25 and seen[0][0].startswith("parent") and seen[0][1] == cases[0]["question"]
        assert outcome["parent_compared"] and len(outcome["paired_results"]) == 9
        for n in range(1, len(seen), 3):
            assert seen[n][1:] == seen[n+1][1:] == seen[n+2][1:]
    assert saved == list(range(4, state["total"] + 1))


def test_campaign_reuses_anchors_and_keeps_blind_panels_on_one_exact_objective():
    batches = [campaign_cases("schedule", 1, ["book", "move"], "fixed", attempt) for attempt in (71, 72)]
    first, second = batches
    assert len(first) == 22
    assert first[:4] == second[:4]
    assert all(row["case"] == "Find the latest opening" for row in first[:18])
    assert all(row["group"] == "control" and row.get("skill") != "schedule" for row in first[-4:])
    unseen = {row["question"] for row in first if row["group"] in ("heldout", "confirmation")}
    assert len(unseen) == 12
    assert unseen.isdisjoint(row["question"] for row in second)
    assert len({row["question"] for row in first}) == 22


def test_focused_challengers_offer_distinct_recipes_and_substantive_interventions():
    base = ["ground"]
    focus = {"id": 7, "skill": "memory", "challenge_index": 3, "attempts": 0, "tried_recipes": []}
    rng = random.Random(93)
    chosen = []
    for attempt in range(25):
        options, _, repeat, _ = campaign_mutations(focus, base, None, rng)
        assert not repeat
        for recipe, _ in options.values():
            assert recipe not in focus["tried_recipes"] and recipe != base
        name, (recipe, _) = next(iter(options.items()))
        chosen.append(name)
        focus["tried_recipes"].append(recipe)
        focus["attempts"] = attempt + 1
    assert "example" in chosen and any(name.startswith("steps_") for name in chosen)
    assert len(set(tuple(sorted(recipe)) for recipe in focus["tried_recipes"])) == 25


def test_a_close_challenger_seeds_a_refinement_without_moving_the_comparison_parent():
    donor = {"id": 14, "name": "Sort by timestamp", "recipe": ["ground", "discovery.timeline"],
             "wins": 1, "heldout_wins": 1, "losses": 0}
    reference = {"id": 9, "name": "Literal answer", "recipe": ["ground", "direct"]}
    campaign = {"id": 17, "skill": "memory", "challenge_index": 3, "attempts": 2,
                "tried_recipes": [donor["recipe"]], "mentors": [donor]}
    cycle = {"sequence": 17, "id": 24, "parent": reference, "campaign": campaign}

    async def infer(phase, system, prompt, *, role, seed, **kwargs):
        if role == "planner":
            assert "Inspiration: Sort by timestamp" in prompt and "Parent for scoring: Literal answer" in prompt
            return json.dumps({"skill": "memory", "challenge": 3, "strategy": "separate",
                               "program": ["move", "other"], "name": "Isolate kits", "hypothesis": "Reject distractions."})
        if role == "parent":
            assert "Lead with the concrete answer" in system
        return "wrong"

    result = asyncio.run(run_discovery(SimpleNamespace(VIOLETT_EXPANSION="test"), {"revision": 1, "recipe": ["ground"]},
                                       cycle, infer, lambda state: None))
    assert result["design_parent_id"] == 14 and result["parent_id"] == 9
    assert result["recipe"] == ["ground", "discovery.timeline", "discovery.separate"]


def test_exhausted_single_changes_can_recombine_even_after_only_ties():
    rng = random.Random(1)
    base = ["verify"]
    tie = {"id": 3, "name": "Tied ledger", "recipe": [*base, "discovery.ledger"], "wins": 0}
    campaign = {"id": 12, "attempts": 0, "skill": "arithmetic", "challenge_index": 1,
                "tried_recipes": [], "recent_attempts": [tie]}
    for _ in range(200):
        options, _, repeat, origin = campaign_mutations(campaign, base, None, rng)
        assert not repeat
        if origin:
            assert origin == tie
            assert any("discovery.ledger" in recipe and len(recipe) == 3 for recipe, _ in options.values())
            break
        campaign["tried_recipes"].extend(recipe for recipe, _ in options.values())
        campaign["attempts"] += 1
    else:
        pytest.fail("The tied lineage was never used after all individual interventions were tried")


@pytest.mark.parametrize(("child_heldout", "child_confirmation", "parent_control", "win"), [
    (True, True, False, True), (True, False, False, False), (True, True, True, False),
])
def test_campaign_win_requires_matching_parent_gains_on_two_fresh_panels(child_heldout, child_confirmation, parent_control, win):
    parent = {"id": 4, "name": "Referee parent", "recipe": ["ground", "discovery.separate"]}
    campaign = {"id": 37, "skill": "memory", "challenge_index": 3, "attempts": 5,
                "tried_recipes": [], "recent_attempts": [{"hypothesis": "Incorrectly followed display order."}]}
    cycle = {"sequence": 8, "id": 88, "parent": parent, "campaign": campaign}
    spec = {"revision": 4, "recipe": ["ground"]}
    saved, calls = [], []

    async def infer(phase, system, prompt, *, role, seed, **kwargs):
        calls.append((role, prompt, seed))
        if role == "planner":
            schema = kwargs["response_schema"]["oneOf"]
            assert len(schema) == 1
            fields = schema[0]["properties"]
            assert fields["challenge"]["enum"] == [3] and fields["skill"]["enum"] == ["memory"]
            assert "Incorrectly followed display order" in prompt
            return json.dumps({"skill": "memory", "challenge": 3, "strategy": fields["strategy"]["enum"][0],
                               "program": ["move", "swap"], "name": "Order changes", "hypothesis": "Reduce wrong bays."})
        case = next(item for item in saved[-1]["cases"] if item["question"] == prompt)
        if role == "candidate" and (case["group"] == "trial" or case["group"] == "heldout" and child_heldout
                                    or case["group"] == "confirmation" and child_confirmation):
            return case["expected"]
        if role == "parent" and case["group"] == "control" and parent_control and "legacy_index" not in case:
            return case["expected"]
        return "wrong"

    result = asyncio.run(run_discovery(SimpleNamespace(VIOLETT_EXPANSION="test"), spec, cycle, infer,
                                       lambda state: saved.append(copy.deepcopy(state))))
    assert len(calls) == 67 and [s["done"] for s in saved] == list(range(1, 68))
    assert result["campaign_win"] is win and result["proposal"] is win
    for start in range(1, len(calls), 3):
        matched = calls[start:start + 3]
        assert [role for role, _, _ in matched] == ["baseline", "candidate", "parent"]
        assert len({pair[1:] for pair in matched}) == 1
    assert result["panel_scores"]["confirmation"]["parent_wins"] == (6 if child_confirmation else 0)
    assert result["panel_scores"]["control"]["parent_losses"] == (2 if parent_control else 0)
    assert result["campaign_id"] == 37 and result["attempt"] == 6 and result["pair_count"] == 22
