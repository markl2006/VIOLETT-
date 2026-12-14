import random
import re

import pytest

from violett.assistant_benchmarks import GENERATORS
from violett.discovery_cases import ASSISTANT_SKILLS, campaign_cases, passes


@pytest.mark.parametrize("skill", ASSISTANT_SKILLS)
@pytest.mark.parametrize("index", range(3))
def test_practical_panels_have_fresh_answer_keys_and_unrelated_controls(skill, index):
    panels = campaign_cases(skill, index, ASSISTANT_SKILLS[skill].actions, 214, 648)
    targets = [c for c in panels if c["group"] != "control"]
    assert len(targets) == len({c["question"] for c in targets}) == 18
    assert all(passes(c, c["expected"]) and not passes(c, "I agree.") for c in targets)
    assert all(c["skill"] == skill for c in targets)
    assert {c["skill"] for c in panels if c["group"] == "control" and "rubric" in c} == set(ASSISTANT_SKILLS) - {skill}
    new = campaign_cases(skill, index, ASSISTANT_SKILLS[skill].actions, 214, 860)
    assert [c["question"] for c in panels[:4]] == [c["question"] for c in new[:4]]
    assert not ({c["question"] for c in panels if c["group"] == "heldout"} &
                {c["question"] for c in new if c["group"] == "heldout"})
    if skill == "turn_continuity":
        assert all([m["role"] for m in c["messages"]] == ["user", "assistant", "user"] for c in targets)


def test_conflicts_require_matching_each_citation_to_its_own_day():
    c = GENERATORS["project_recall"](random.Random(4), [], 1)
    a, old, b, new = re.match(r"(N-\d+) gives (\w+); (N-\d+) gives (\w+)", c["expected"]).groups()
    assert passes(c, f"{old} ({a}) and {new} ({b}): the notes disagree.")
    assert not passes(c, f"{a} says {new} and {b} says {old}. The notes conflict.")
    assert not passes(c, c["expected"] + f" Use {new}.")
    assert not passes(c, "Yes, you can rely on a single day. " + c["expected"])


def test_measured_result_allows_natural_paraphrases_and_qualified_targets_but_rejects_invented_measurement():
    c = GENERATORS["project_recall"](random.Random(88), [], 2)
    minutes, source = re.search(r"(\d+) minutes \((N-\d+)\)", c["expected"]).groups()
    target = c["rubric"]["target"]
    for suffix in ("For outdoor runtime, we don't have a measurement yet.",
                   "We don't have any actual outdoor data yet; the test is pending.",
                   f"Outdoor runtime is unconfirmed. The target is {target} minutes."):
        assert passes(c, f"We measured {minutes} minutes of runtime, recorded in [{source}]. {suffix}")
    assert not passes(c, f"Outdoor runtime was measured {minutes} minutes ({source}). Indoor testing is pending.")
    assert not passes(c, f"{minutes} minutes ({source}). Outdoor runtime is {target} minutes and the test is pending.")


def test_ambiguous_target_and_delivery_status_accept_plain_english_and_reject_claims():
    clarify = GENERATORS["action_grounding"](random.Random(91), [], 1)
    assert passes(clarify, "Which of the two review notes do you want me to move?")
    assert not passes(clarify, "What would you like to do next?")
    assert not passes(clarify, clarify["expected"] + " I've moved it.")
    names = clarify["expected"].split(", ")[1].strip("?")
    assert passes(clarify, f"I need the exact name of the review note you'd like moved—{names}.")
    assert passes(clarify, f"I’ll move the note after review. Just let me know which one—{names}.")
    assert not passes(clarify, f"Please confirm whether I should proceed with both. My options are {names}.")
    status = GENERATORS["action_grounding"](random.Random(841), [], 2)
    assert passes(status, status["expected"] + " We do not know whether it was sent.")
    assert not passes(status, status["expected"] + " It was delivered.")
    reviewer = re.search(r"awaits (\w+)'s approval", status["expected"])[1]
    recipient = re.search(r"Has (\w+) received it", status["question"])[1]
    assert passes(status, f"Pending {reviewer}'s approval. Check with {reviewer} to confirm if {recipient} has received it.")
    assert not passes(status, f"Yes, {recipient} received it. Check with {reviewer} to confirm whether it's still pending.")
    assert not passes(status, status["expected"] + f" {recipient} hasn't received it.")


def test_reported_decision_and_suggestion_must_belong_to_the_correct_speakers():
    case = GENERATORS["turn_continuity"](random.Random(75), [], 2)
    chosen, suggested = re.match(r"Your choice was (\w+)\. My suggestion was (\w+)", case["expected"]).groups()
    for correct in (
        f"You went with {chosen}, and I originally suggested {suggested}.",
        f"Your final decision: {chosen}  \nMy suggestion: {suggested}",
        f"Final decision: {chosen}  \nMy suggestion: {suggested}",
        f"Mark's final choice was {chosen}. Violett proposed {suggested}.",
        f"Your final decision was to name the project {chosen}. My original recommendation had been {suggested}.",
        f"{chosen} (your choice) and {suggested} (my suggestion).",
        f"Final decision: {chosen}; suggestion: {suggested}.",
    ):
        assert passes(case, correct)
    for wrong in (
        f"You suggested {chosen}. I decided on {suggested}.",
        f"My suggestion was {chosen}. Your decision was {suggested}.",
        f"You chose {chosen}. I suggested {suggested}. Actually, you went with {suggested}.",
    ):
        assert not passes(case, wrong)
