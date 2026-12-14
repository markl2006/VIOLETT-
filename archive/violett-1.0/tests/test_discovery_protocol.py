import asyncio
import copy
import json
from types import SimpleNamespace

import pytest

from violett.discovery import run_discovery
from violett.discovery_protocol import DEFAULT_ROUTE, material_recipe, material_trials
from violett.inference_variants import ALTERNATE_WEIGHTS, EVIDENCE, INFERENCE_VARIANTS, REVISE, preparation_schema, scoped_key


def test_material_budget_allows_only_untried_routes_and_one_justified_recheck():
    alt, evidence, revise = ALTERNATE_WEIGHTS.key, EVIDENCE.key, REVISE.key
    available = [evidence, revise, alt]
    assert material_trials(available, []) == [alt, evidence, revise]
    outcomes = [{"material_key": alt, "heldout_wins": 0, "confirmation_wins": 0},
                {"material_key": evidence, "heldout_wins": 1, "confirmation_wins": 0},
                {"material_key": revise, "confirmation_wins": 1, "parent_losses": 1}]
    assert material_trials(available, outcomes) == [evidence]
    assert material_trials(available, [*outcomes, {"material_key": evidence}]) == []
    assert material_trials([evidence, revise], [], [alt], [revise]) == [evidence, DEFAULT_ROUTE]
    assert material_trials([evidence], [{"material_key": evidence, "material_heldout_wins": 1}], [], [evidence]) == [evidence]
    assert material_trials([evidence], []) == [evidence]
    assert material_trials([evidence], [{"material_key": evidence, "heldout_wins": 2,
                                         "material_heldout_wins": 0}]) == []


def _small_campaign(*args):
    # Use a multi-turn, routable project request on each scored panel and a short
    # unrelated control so tests can assert call counts and matching independently.
    rows = []
    for group in ("trial", "heldout", "confirmation", "control"):
        turns = [{"role": "user", "content": f"My project notes record the {group} review at 3."},
                 {"role": "assistant", "content": "Understood."},
                 {"role": "user", "content": "My project notes say the project review is at 8. What time was confirmed for my project?"}]
        if group == "control":
            turns = [{"role": "user", "content": "What is 4 plus 4?"}]
        rows.append({"case": group, "group": group, "expected": "8", "question": str(turns),
                     "messages": turns, "seed": 111, "skill": "arithmetic"})
    return rows


def test_scoped_trials_preserve_other_approved_routes_and_only_compare_the_focused_skill():
    skill = "project_recall"
    alternate, evidence, revise = (scoped_key(v.key, skill) for v in (ALTERNATE_WEIGHTS, EVIDENCE, REVISE))
    other = scoped_key(REVISE.key, "turn_continuity")
    assert material_trials(INFERENCE_VARIANTS, [], [other], skill=skill) == [alternate, evidence, revise]
    assert material_trials(INFERENCE_VARIANTS, [], [other, evidence], skill=skill) == [alternate, revise, DEFAULT_ROUTE]
    assert material_recipe(["clarify", evidence, other], alternate, skill=skill) == ["clarify", alternate, other]
    assert material_recipe(["ground", EVIDENCE.key, other], alternate, skill=skill) == ["ground", EVIDENCE.key, other, alternate]
    assert material_recipe([EVIDENCE.key, other, alternate], DEFAULT_ROUTE, skill=skill) == [EVIDENCE.key, other]
    # New scoped preparation also constrains JSON generation; an older approved broad preparation did not.
    assert material_trials(INFERENCE_VARIANTS, [], [EVIDENCE.key, other], skill=skill) == [alternate, evidence, revise]
    assert material_trials(INFERENCE_VARIANTS, [], [ALTERNATE_WEIGHTS.key, other], skill=skill) == [evidence, revise]
    assert material_trials([other], [], [], skill=skill) == []


@pytest.mark.parametrize("variant", [
    INFERENCE_VARIANTS[key] for family in (ALTERNATE_WEIGHTS, EVIDENCE, REVISE)
    for key in (family.key, scoped_key(family.key, "project_recall"))
])
def test_legacy_discovery_measures_its_three_methods_and_costs(monkeypatch, variant):
    monkeypatch.setattr("violett.discovery.campaign_cases", _small_campaign)
    campaign = {"skill": "project_recall", "challenge_index": 1, "id": 1, "attempts": 0,
                "capabilities": [variant.key], "material_attempts": []}
    cycle = {"id": 11, "sequence": 1, "campaign": campaign}
    calls, snapshots = [], []
    interrupt = bool(variant.preparation_tokens)

    def save(state):
        nonlocal interrupt
        snapshots.append(copy.deepcopy(state))
        if interrupt and "preparation" in state:
            interrupt = False
            raise InterruptedError()

    async def infer(phase, system, prompt, *, role, seed, measurements, **kwargs):
        assert measurements
        calls.append((role, seed, kwargs))
        if role == "planner":
            reply = json.dumps(dict(skill="project_recall", challenge=1, program=["correct", "quote"],
                                    name="Use evidence", hypothesis="Choose the confirmed date", strategy=variant.key))
        elif "preparation" in phase:
            assert kwargs["response_schema"] == preparation_schema(variant)
            if variant.method == EVIDENCE.key:
                reply = json.dumps({"quotes": [{"turn": 3, "quote": "the project review is at 8"}]})
            else:
                reply = json.dumps({"draft": "8"})
        else:
            reply = "8" if role == "candidate" else "9"
        return {"reply": reply, "model": "alternate.gguf" if kwargs.get("model_key") == "bundled_1b" else "live.gguf",
                "tokens": 5, "duration_ms": 17}

    args = (SimpleNamespace(VIOLETT_EXPANSION="test"), {"revision": 1, "recipe": ["ground"]}, cycle, infer, save)
    if interrupt:
        with pytest.raises(InterruptedError):
            asyncio.run(run_discovery(*args))
        cycle["checkpoint"] = copy.deepcopy(snapshots[-1])
    result = asyncio.run(run_discovery(*args))
    prep_calls = 3 if variant.preparation_tokens else 0
    assert result["done"] == result["total"] == len(calls) == 9 + prep_calls
    assert [s["done"] for s in snapshots] == list(range(1, result["total"] + 1))
    assert result["arm_compute"]["baseline"]["answers"] == 4
    candidate = result["arm_compute"]["candidate"]
    assert candidate["calls"] == 4 + prep_calls and candidate["tokens"] == 5 * candidate["calls"]
    assert candidate["duration_ms"] == 17 * candidate["calls"] and candidate["changed_route_answers"] == 3
    assert candidate["usable_preparations"] == prep_calls and "preparation" not in result
    assert result["different_model_answers"] == (0 if prep_calls else 3)
    assert result["identical_replies"] == 0 and result["campaign_win"]
    assert [r for r, _, _ in calls].count("planner") == 1
    live, alt = [opts for role, _, opts in calls if role == "baseline"][0], [
        opts for role, _, opts in calls if role == "candidate" and opts["max_tokens"] == 320][0]
    assert len(live["messages"]) == 4 and live["temperature"] == .3 and live["max_tokens"] == alt["max_tokens"]
    if variant.method == ALTERNATE_WEIGHTS.key:
        assert live["messages"] == alt["messages"] and live["temperature"] == alt["temperature"]
        assert candidate["models"] == {"alternate.gguf": 3, "live.gguf": 1}


def test_direct_recipe_after_approval_measures_already_approved_two_pass_baseline(monkeypatch):
    monkeypatch.setattr("violett.discovery.campaign_cases", _small_campaign)
    cycle = {"id": 51, "sequence": 2, "campaign": {
        "id": 7, "skill": "project_recall", "challenge_index": 1, "attempts": 1,
        "capabilities": [REVISE.key], "material_attempts": [],
    }}
    async def infer(phase, system, prompt, *, role, **kwargs):
        return {"model": "live.gguf", "duration_ms": 3, "tokens": 1,
                "reply": '{"draft":"8"}' if "preparation" in phase else "8"}

    result = asyncio.run(run_discovery(SimpleNamespace(VIOLETT_EXPANSION="test"),
                                       {"revision": 3, "recipe": [REVISE.key]}, cycle, infer, lambda _: None))
    assert result["material_key"] == DEFAULT_ROUTE
    assert result["arm_compute"]["baseline"]["calls"] == 7 and result["arm_compute"]["candidate"]["calls"] == 4
    assert result["identical_replies"] == 4 and result["campaign_saturated"] and not result["proposal"]


def test_scoring_gain_without_actual_changed_weights_cannot_trigger_recheck_or_proposal(monkeypatch):
    monkeypatch.setattr("violett.discovery.campaign_cases", _small_campaign)
    cycle = {"id": 41, "sequence": 1, "campaign": {
        "id": 5, "skill": "project_recall", "challenge_index": 1, "attempts": 0,
        "capabilities": [ALTERNATE_WEIGHTS.key], "material_attempts": [],
    }}

    async def infer(phase, system, prompt, *, role, **kwargs):
        return {"model": "same-weights.gguf", "duration_ms": 4, "tokens": 1,
                "reply": "8" if role == "candidate" else "9"}

    result = asyncio.run(run_discovery(SimpleNamespace(VIOLETT_EXPANSION="test"),
                                       {"revision": 1, "recipe": []}, cycle, infer, lambda _: None))
    assert result["heldout_wins"] == result["confirmation_wins"] == 1
    assert result["material_heldout_wins"] == result["material_confirmation_wins"] == 0
    assert result["different_model_answers"] == 0 and result["campaign_saturated"]
    assert not result["proposal"] and not result["campaign_win"] and not result["survives"]


def test_preexisting_broad_allocation_honored_after_scoped_inventory_is_installed(monkeypatch):
    monkeypatch.setattr("violett.discovery.campaign_cases", _small_campaign)
    cycle = {"id": 14, "sequence": 4, "campaign": {
        "id": 9, "skill": "project_recall", "challenge_index": 1, "attempts": 0,
        "capabilities": list(INFERENCE_VARIANTS), "material_attempts": [], "planned_key": ALTERNATE_WEIGHTS.key,
    }}

    async def infer(phase, system, prompt, *, role, **kwargs):
        return {"model": kwargs.get("model_key", "live"), "duration_ms": 2, "tokens": 1, "reply": "8"}

    result = asyncio.run(run_discovery(SimpleNamespace(VIOLETT_EXPANSION="test"), {"revision": 1, "recipe": []},
                                       cycle, infer, lambda _: None))
    assert result["material_key"] == ALTERNATE_WEIGHTS.key
    assert not result["campaign_saturated"]
