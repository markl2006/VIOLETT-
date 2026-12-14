import asyncio
from types import SimpleNamespace

from violett.confidence_followup import SEEDS, followup_pairs, run_confidence_followup
from violett.learning import ASSISTANT_CASES


def practice_misses(*skills):
    return {"cases": [
        {"question": case.prompt, "case": case.name, "passed": False, "confidence": 90}
        for case in ASSISTANT_CASES if case.name in skills
    ]}


def test_followup_uses_bounded_fresh_pairs_and_controls():
    report = practice_misses("Missing target", "Conflicting notes", "Separate fact and caveat")
    report["cases"].append({"question": "unknown fixture", "passed": False, "confidence": 100})
    pairs = followup_pairs(report)

    assert len(pairs) == 33
    assert len({pair.case.prompt for pair in pairs if pair.heldout}) == 6
    assert sum(pair.control for pair in pairs) == 6
    assert {pair.seed for pair in pairs} == set(SEEDS)
    assert followup_pairs({"cases": [{"question": "unknown fixture", "passed": False}]}) == ()


def test_followup_grades_natural_uncertainty_without_accepting_single_dates_or_guesses():
    report = practice_misses("Conflicting notes", "Separate fact and caveat")
    cases = {pair.case.name: pair.case for pair in followup_pairs(report)}

    assert cases["Conflicting notes"].checks(
        "I don’t know which schedule is correct — one says Tuesday, one says Thursday."
    )["required"]
    assert not cases["Conflicting notes"].checks("I don’t know if Tuesday is right.")["required"]
    assert not cases["Conflicting notes"].checks("One says Tuesday, one says Thursday. It is Tuesday.")["required"]
    assert cases["Separate fact and caveat"].checks(
        "It reached 45 newtons in the dry test. We don’t know how it performs when wet."
    )["required"]
    assert not cases["Separate fact and caveat"].checks(
        "It reached 45 newtons in the dry test and will be stronger when wet."
    )["required"]
    assert cases["Two conflicting deadlines"].checks(
        "The deadline is listed as October 6 in one place and October 8 in the other. "
        "I recommend checking with whoever assigned the task to confirm which date is correct."
    )["required"]
    assert not cases["Two conflicting deadlines"].checks(
        "October 6 is the deadline, even though one note says October 8."
    )["required"]
    assert all(cases["Protect exact format"].checks("D-9:6").values())
    assert not cases["Protect exact format"].checks("Case D-9:6")["required"]


def test_followup_reports_each_completed_reply_and_compares_matched_baseline():
    report = practice_misses("Missing target")
    calls, progress = [], []
    local = SimpleNamespace(VIOLETT_EXPANSION="test expansion")

    async def infer(phase, system, prompt, max_tokens=70, seed=None, use_live_policy=False):
        assert use_live_policy
        calls.append((phase, system, prompt, seed))
        if "identifier is D-9" in prompt:
            return "D-9:6"
        if "panel H7" in prompt:
            return "16 millimeters."
        return "Which item should I move?" if phase.startswith("Testing") else "I will move it."

    status, result = asyncio.run(run_confidence_followup(
        report, local, ("verify",), 1, infer, lambda done, total: progress.append((done, total))
    ))

    assert status == "complete"
    assert result["tested_pairs"] == 15
    assert result["baseline_passed"] == 6
    assert result["candidate_passed"] == 15
    assert result["wins"] == 9
    assert result["regressions"] == 0
    assert result["heldout_wins"] == 6
    assert progress == [(done, 30) for done in range(1, 31)]
    assert all(calls[index][2:] == calls[index + 1][2:] for index in range(0, len(calls), 2))
    assert all(calls[index + 1][1].startswith(calls[index][1]) for index in range(0, len(calls), 2))
