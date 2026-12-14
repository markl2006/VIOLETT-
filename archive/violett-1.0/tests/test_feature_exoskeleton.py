import copy
import json

import pytest

from violett.feature_exoskeleton import (
    BASE_SOURCE, FEATURE_BRIEFS, apply_features, author_messages, author_schema, build_cases, compile_feature, grade,
)


def rule(**kwargs):
    return {"label": "decision", "speaker": "user", "terms": ["confirmed"], "match": "any",
            "order": "latest", "take": 1, **kwargs}


def proposal(*rules, when="project_notes", split="lines"):
    return {"objective": "project_handoff", "name": "Trace a decision",
            "reason": "Keep a confirmed decision alongside its owner and earlier constraints.",
            "program": {"when": when, "split": split, "rules": list(rules or (rule(),))}}


def test_base_and_copy_share_input_and_only_emit_exact_attributed_passages():
    messages = [
        {"role": "system", "content": "Invisible system material. Confirmed secrets."},
        {"role": "user", "content": "Our project is Cedar. Keep the three-slide constraint."},
        {"role": "assistant", "content": "I suggested red covers."},
        {"role": "user", "content": "My project notes\nConfirmed Tuesday.\nConfirmed Wednesday instead.\nWhat is current?"},
    ]
    source = compile_feature(json.dumps(proposal(
        rule(terms=["Confirmed", "confirmed"]), rule(label="constraint", terms=["constraint"], order="earliest"),
        rule(label="source", speaker="assistant", terms=[]))), "project_handoff")
    before = copy.deepcopy(messages)
    assert apply_features(BASE_SOURCE, messages) == before
    answer_input = apply_features(source, messages)
    assert messages == before
    assert answer_input[-1]["role"] == "user"
    index = json.loads(answer_input[-1]["content"])
    assert index["user_request"] == before[-1]["content"]
    assert [(row["turn"], row["speaker"], row["excerpt"]) for row in index["evidence_index"]] == [
        (3, "user", "Confirmed Wednesday instead."), (1, "user", "Our project is Cedar. Keep the three-slide constraint."),
        (2, "assistant", "I suggested red covers."),
    ]
    assert "Invisible" not in answer_input[-1]["content"] and source["features"][0]["reason"] not in str(answer_input)
    assert source["features"][0]["program"]["rules"][0]["terms"] == ["confirmed"]
    assert BASE_SOURCE == {"version": 1, "features": []}


def test_composed_program_changes_execution_and_accepts_new_words():
    messages = [{"role": "user", "content": "Project notes\nTuned the cryostat. Calibrated the cryostat today.\n"
                                            "My son likes crayons."}]
    source = compile_feature(proposal(rule(terms=["calibrated", "cryostat"], match="all"), split="sentences"), "project_handoff")
    selected = json.loads(apply_features(source, messages)[-1]["content"])["evidence_index"]
    assert selected[0]["excerpt"] == "Calibrated the cryostat today." and len(selected) == 1
    earliest = compile_feature(proposal(rule(terms=["cryostat"], order="earliest"), split="sentences"), "project_handoff")
    assert json.loads(apply_features(earliest, messages)[-1]["content"])["evidence_index"][0]["excerpt"] == "Tuned the cryostat."


@pytest.mark.parametrize("text", ["What's the weather?", "Here are my notes about the unconfirmed test."])
def test_unrelated_request_or_nonmatching_whole_word_returns_identical_input(text):
    messages = [{"role": "user", "content": text}]
    assert apply_features(compile_feature(proposal(), "project_handoff"), messages) == messages


@pytest.mark.parametrize("mutation", [
    lambda p: p.update(python="import os"),
    lambda p: p["program"].update(code="exec(anything)"),
    lambda p: p["program"]["rules"][0].update(terms=[".*"]),
    lambda p: p["program"]["rules"][0].update(terms=["one two three four five"]),
    lambda p: p["program"]["rules"][0].update(terms=["a"] * 6),
    lambda p: p["program"]["rules"][0].update(speaker="system"),
    lambda p: p["program"]["rules"][0].update(take=True),
    lambda p: p["program"].update(rules=[]),
    lambda p: p["program"].update(when="network"),
    lambda p: p.update(objective="open_actions"),
    lambda p: p.update(name="foo\nbar"),
])
def test_invalid_source_is_rejected_without_running_it(mutation):
    source = proposal()
    mutation(source)
    with pytest.raises(ValueError):
        compile_feature(source, "project_handoff")


def test_duplicate_fields_and_untrusted_saved_sources_are_refused():
    with pytest.raises(ValueError, match="Duplicate"):
        compile_feature('{"name":"A","name":"B"}', "project_handoff")
    with pytest.raises(ValueError):
        compile_feature("[" * 4000 + "]" * 4000, "project_handoff")
    with pytest.raises(ValueError):
        apply_features({"version": True, "features": []}, [{"role": "user", "content": "hello"}])
    raw = proposal()
    raw["program"]["rules"][0]["take"] = 999999
    with pytest.raises(ValueError):
        apply_features({"version": 1, "features": [raw]}, [{"role": "user", "content": "Here are notes"}])


@pytest.mark.parametrize("objective", FEATURE_BRIEFS)
def test_cases_have_independent_answer_keys_and_hidden_holdouts(objective):
    cases = build_cases(objective, 416)
    assert cases == build_cases(objective, 416)
    assert cases != build_cases(objective, 417)
    assert {group: sum(c["group"] == group for c in cases) for group in ("development", "heldout", "control")} == {
        "development": 3, "heldout": 6, "control": 3}
    assert len(set(c["question"] for c in cases)) == len(cases)
    author_input = str(author_messages(objective, {"idea": "try preserving speaker attribution"}))
    assert author_schema(objective)["properties"]["objective"]["enum"] == [objective]
    for case in cases:
        assert grade(case, case["expected"]) and not grade(case, "I can't tell from here.")
        assert case["question"] not in author_input
        assert all(set(m) == {"role", "content"} and m["role"] in {"user", "assistant"} for m in case["messages"])


def test_action_grader_rejects_both_a_wrong_claim_and_a_third_task():
    case = build_cases("open_actions", 55)[0]
    a, b = case["only_ids"]
    assert grade(case, f"{b} and {a}")
    assert not grade(case, f"Don't start {a} or {b}.")
    assert not grade(case, f"{a} and {b} and T-99999")


def test_stated_unknown_audience_is_a_failure_even_if_the_right_recipient_appears_elsewhere():
    case = build_cases("request_continuity", 181)[1]
    who, _, spec = case["expected"].partition(", ")
    assert not grade(case, f"Final audience: not specified\nDeliverable: {spec} for {who}\nSize limit: {spec}")
    assert grade(case, f"The original audience was not specified. The final audience is {who}. {spec}")
    assert grade(case, f"The audience was not specified in the original request. It is {who}. {spec}")


def test_handoff_grader_rejects_contradictory_unknown_current_fields_but_allows_prior_uncertainty():
    case = build_cases("project_handoff", 222)[3]
    for label in ("Lead", "Status", "Review date", "Next action", "Source note ID"):
        assert not grade(case, f"{label}: unknown\n{case['expected']}")
    assert grade(case, "The initial status was unknown. " + case["expected"])


def computed(lines, operation="sum_minutes", **overrides):
    feature_rule = {"aggregate": operation, "terms": ["ready"], "exclude": ["done", "blocked"], **overrides}
    program = compile_feature(proposal(rule(**feature_rule)), "project_handoff")
    messages = [{"role": "user", "content": "Project notes\n" + "\n".join(lines) + "\nHow much time should I reserve?"}]
    reply_input = apply_features(program, messages)
    return [] if messages == reply_input else json.loads(reply_input[-1]["content"]).get("computed_aggregates", [])


def test_arithmetic_collects_all_matching_rows_even_when_display_take_is_one():
    lines = ["Ready: label the fixture, 17 minutes.", "Ready: mock up the board, 23 min.",
             "Ready: clean the bench, 11 minutes.", "Previously ready, now done: 18 minutes.",
             "Was ready, currently blocked: 29 minutes."]
    result, = computed(lines)
    assert result["operation"] == "sum_minutes" and result["value"] == 51
    assert [i["minutes"] for i in result["inputs"]] == [17, 23, 11]
    assert [i["excerpt"] for i in result["inputs"]] == lines[:3]
    assert all(i["speaker"] == "user" and i["turn"] == 1 for i in result["inputs"])
    count, = computed(lines, "count")
    assert count["value"] == 3 and all("minutes" not in i for i in count["inputs"])


@pytest.mark.parametrize("estimate", ["2 hours and 8 minutes", "45–60 minutes", "10 or 20 min",
                                      "4.5 minutes", "15 minutes per fixture", "duration missing",
                                      "about 13 minutes", "under 45 minutes", "30 mins plus 10 minutes",
                                      "thirty minutes plus 5 minutes", "15 minutes or 20 depending on staffing"])
def test_arithmetic_withholds_partial_or_ambiguous_total(estimate):
    assert computed(["Ready: calibrate, 10 minutes.", f"Ready: assemble, {estimate}."]) == []


def test_bounded_aggregate_does_not_claim_partial_total_when_too_many_records_matched():
    assert computed([f"Ready: task {n} needs 15 minutes" for n in range(12)]) == []


def test_independent_aggregate_gold_matches_valid_program_on_fresh_data():
    feature = proposal(rule(aggregate="sum_minutes", exclude=["blocked", "done"], terms=["ready"]))
    feature["objective"] = "remaining_effort"
    source = compile_feature(feature, "remaining_effort")
    for case in build_cases("remaining_effort", 1809):
        if case["group"] == "control":
            continue
        raw = apply_features(source, case["messages"])[-1]["content"]
        aggregate = json.loads(raw).get("computed_aggregates")
        answer = str(aggregate[0]["value"]) if aggregate else "unknown"
        assert grade(case, answer)
