from collections import Counter
from copy import deepcopy

import pytest
import re

from violett.discovery_cases import passes
from violett.inference_variants import ALTERNATE_WEIGHTS, EVIDENCE, HANDOFF, INFERENCE_VARIANTS, REVISE, scoped_key
from violett.tournament_protocol import (
    FACETS, STAGES, build_panels, candidate_lineup, prioritize_lineup, rank_survivors, route_plan, stage_summary,
)


def test_lineup_is_real_diverse_and_deployable_with_installed_weights():
    base = ["ground"]
    lineup = candidate_lineup(base, INFERENCE_VARIANTS)
    assert len({c["name"] for c in lineup}) == len({c["id"] for c in lineup}) == len(lineup) == 64
    for candidate in lineup:
        assert candidate["recipe"][0] == "ground"
        assert candidate["rationale"] and {INFERENCE_VARIANTS[r].scope for r in candidate["recipe"][1:]} == set(FACETS)
    available = [key for key, v in INFERENCE_VARIANTS.items() if v.model_key == "live"]
    assert len(candidate_lineup(base, available)) == 27
    assert not candidate_lineup(base, [])
    assert base == ["ground"]
    ranked = prioritize_lineup(lineup, [])
    assert {c["id"] for c in ranked} == {c["id"] for c in lineup}
    for scope in FACETS:
        counts = Counter(next(INFERENCE_VARIANTS[r].method for r in c["recipe"][1:]
                              if INFERENCE_VARIANTS[r].scope == scope) for c in ranked[:18])
        assert len(counts) == 4 and max(counts.values()) - min(counts.values()) <= 2
    assert ranked == prioritize_lineup(list(reversed(lineup)), [])


def test_existing_approved_route_can_be_replaced_or_removed_without_a_cosmetic_clone():
    base = ["ground", scoped_key(REVISE.key, "project_recall")]
    roster = candidate_lineup(base, INFERENCE_VARIANTS)
    assert any(all(not r.endswith("project_recall") for r in c["recipe"]) for c in roster)
    assert all(base[1] not in c["recipe"] for c in roster)
    assert len(roster) == 64
    broad = candidate_lineup(["ground", ALTERNATE_WEIGHTS.key], INFERENCE_VARIANTS)
    assert len(broad) == 27  # Broad and scoped 1B execute the same method on this objective.
    assert "ground" in broad[0]["recipe"] and ALTERNATE_WEIGHTS.key in broad[0]["recipe"]


def test_panels_are_disjoint_reproducible_fresh_and_score_their_own_keys():
    panels = build_panels(123)
    assert [len(panels[stage]) for stage in STAGES] == [21, 40, 40]
    assert panels == build_panels(123) and panels != build_panels(124)
    all_cases = sum(panels.values(), [])
    assert len({case["question"] for case in all_cases}) == len(all_cases)
    assert len({case["id"] for case in all_cases}) == len(all_cases)
    previous = {c["question"] for c in all_cases}
    assert not previous.intersection(c["question"] for panel in build_panels(123, previous).values() for c in panel)
    for case in all_cases:
        assert passes(case, case["expected"])
        if case["group"] != "control":
            key = scoped_key(HANDOFF.key, case["skill"])
            messages, variant = route_plan([key], case, "test")
            assert variant and variant.key == key
            assert messages[-1]["role"] == "user" and "rubric" not in str(messages)


def outputs(cases, wins=2, route=REVISE):
    baseline, challenger = {}, {}
    pending = Counter({scope: wins for scope in FACETS})
    for case in cases:
        skill = case["skill"]
        control = case["group"] == "control"
        miss = not control and pending[skill] > 0
        baseline[case["id"]] = {"reply": "cannot answer" if miss else case["expected"], "route": "direct",
                                "model": "live.gguf", "prep_used": False, "changed_input": False}
        key = "direct" if control else scoped_key(route.key, skill)
        challenger[case["id"]] = {"reply": case["expected"], "route": key,
                                  "model": "alternate.gguf" if not control and route == ALTERNATE_WEIGHTS else "live.gguf",
                                  "prep_used": bool(not control and route.preparation_tokens),
                                  "changed_input": not control and route == HANDOFF}
        if miss:
            pending[skill] -= 1
    return baseline, challenger


@pytest.mark.parametrize("method", [HANDOFF, EVIDENCE, REVISE, ALTERNATE_WEIGHTS])
def test_fresh_round_requires_two_attributable_gains_in_all_facets_without_any_regressions(method):
    cases = build_panels(103)["final"]
    base, trial = outputs(cases, route=method)
    score = stage_summary("final", cases, base, trial)
    assert score["qualified"] and score["wins"] == score["material_wins"] == 6
    assert score["baseline_passed"] == 34 and score["candidate_passed"] == 40
    assert all(f["total"] == 12 and f["material_wins"] == 2 for f in score["facets"].values())
    duplicate = deepcopy(trial)
    for key, row in duplicate.items():
        row.update(route=base[key]["route"], model=base[key]["model"], prep_used=False, changed_input=False)
    partial = stage_summary("final", cases, base, duplicate)
    assert not partial["qualified"] and partial["wins"] == 6 and partial["material_wins"] == 0
    for record in trial.values():
        record.update(model="live.gguf", prep_used=False, changed_input=False)
    assert not stage_summary("final", cases, base, trial)["qualified"]


def test_control_and_missing_evidence_block_allocation_and_no_stage_can_promote_with_one_facet():
    panels = build_panels(212)
    for stage, cases in panels.items():
        base, trial = outputs(cases)
        control = next(c["id"] for c in cases if c["group"] == "control")
        trial[control]["reply"] = "incorrect"
        score = stage_summary(stage, cases, base, trial)
        assert score["control_losses"] == 1 and not score["qualified"]
        del trial[control]
        assert not stage_summary(stage, cases, base, trial)["complete"]
        assert not stage_summary(stage, cases[:-1], base, trial)["qualified"]
        if stage != "screen":
            base, trial = outputs(cases)
            for c in cases:
                if c["skill"] == "turn_continuity":
                    base[c["id"]]["reply"] = c["expected"]
            score = stage_summary(stage, cases, base, trial)
            assert score["wins"] == 4 and not score["qualified"]


@pytest.mark.parametrize("stage", ["semifinal", "final"])
def test_fresh_panel_requires_complete_conversational_handoff_even_if_the_reference_also_misses(stage):
    cases = build_panels(101)[stage]
    briefing, = [case for case in cases if case.get("integration")]
    person, deliverable, day, source, ready = re.fullmatch(
        r"(\w+) · (\w+) · (\w+) \((N-\d+)\) · start (T-\d+)\.", briefing["expected"]
    ).groups()
    messages, _ = route_plan([], briefing, "test")
    assert len(messages) == 4 and person in messages[1]["content"] and person not in messages[-1]["content"]
    paraphrase = f"{person} gets the {deliverable}. We meet on {day[:3]}. per [{source}]. {ready} can start now."
    assert passes(briefing, paraphrase)
    for fact in (person, deliverable, day[:3], source, ready):
        assert not passes(briefing, paraphrase.replace(fact, "unknown"))
    assert not passes(briefing, f"{paraphrase} Wait, {ready} is blocked.")
    base, trial = outputs(cases)
    handoff_id = briefing["id"]
    base[handoff_id]["reply"] = trial[handoff_id]["reply"] = "Waiting for your notes."
    score = stage_summary(stage, cases, base, trial)
    assert score["complete"] and not score["qualified"] and not score["handoff_passed"]
    assert score["losses"] == 0 and score["material_wins"] == 6
    trial[handoff_id]["reply"] = paraphrase
    assert stage_summary(stage, cases, base, trial)["qualified"]


def test_screen_drops_ties_and_loss_and_advances_based_on_weakest_skill_then_cost():
    cases = build_panels(8)["screen"]
    base, trial = outputs(cases, wins=1)
    strong = stage_summary("screen", cases, base, trial)
    tied = stage_summary("screen", cases, trial, trial)
    assert strong["qualified"] and not tied["qualified"]
    scores = {f"c{i:02}": {**strong, "duration_ms": 30 - i} for i in range(30)}
    scores["bad"] = tied
    winners = rank_survivors("screen", scores)
    assert len(winners) == 9 and winners == [f"c{i}" for i in range(29, 20, -1)]
    for r in scores.values():
        r["qualified"] = False
    assert rank_survivors("screen", scores) == []


def test_ranking_uses_facet_feedback_once_per_reused_observation():
    lineup = candidate_lineup([], INFERENCE_VARIANTS)
    target = next(c for c in lineup if all(INFERENCE_VARIANTS[k].method == HANDOFF.key for k in c["recipe"]))
    cases = build_panels(212)["screen"]
    base, trial = outputs(cases, wins=2, route=HANDOFF)
    result = {"recipe": target["recipe"], "panel_id": 18, "summary": stage_summary("screen", cases, base, trial)}
    ranked = prioritize_lineup(lineup, [result])
    assert ranked[0]["id"] == target["id"]
    assert ranked == prioritize_lineup(lineup, [result] * 12)
