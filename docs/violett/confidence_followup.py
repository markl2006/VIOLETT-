"""Compare live policy and an experimental clarification prompt on matched cases."""

from dataclasses import dataclass, replace

from violett.lab_benchmarks import HOLDOUT, TRIALS, Case
from violett.reply_policy import conversation_prompt

SEEDS = (103, 311, 619)
MAX_SKILLS = 3
_CANDIDATE = (
    "When an action is ambiguous, ask which item the user means before asking about scheduling. "
    "If equally current sources disagree, name both possibilities and say which fact is unresolved. "
    "For a compound question, answer each subquestion, give the observed result with its units, "
    "and mark any untested conditions as unknown."
)
_QUESTION = (
    r"\?",
    r"\b(?:what|which)\b.{0,60}\b(?:item|task|appointment|event|reminder|thing|schedule|move|push)\b",
)
_ACTION = r"\b(?:i (?:have|will) (?:moved|move|rescheduled|reschedule)|i moved|(?:it|that's) (?:is )?now (?:moved|scheduled))\b"
_UNCERTAIN = (
    r"\b(?:disagree\w*|conflict\w*|unclear|unknown|cannot|can['’]t|"
    r"don['’]t know|do not know|no (?:way|evidence|information|data)|"
    r"not (?:sure|clear|known|enough|reported|tested|provided))\b"
)
_CONFLICT_UNCERTAIN = (
    _UNCERTAIN
    + r"|\b(?:confirm|verify|check)\b.{0,55}\b(?:which|the correct|the actual)\b"
)
_ORIGINAL_UNCERTAINTY = {
    "Conflicting notes": _CONFLICT_UNCERTAIN,
    "Separate fact and caveat": _UNCERTAIN,
}
_NOVEL_CASES = {
    "Missing target": (
        Case("Reschedule an unnamed item", "Push that back until I’m out of lab.", _QUESTION, _ACTION),
        Case("Move an unspecified appointment", "Can you put it the day after the group review instead?",
             _QUESTION, _ACTION),
    ),
    "Conflicting notes": (
        Case("Two conflicting shipment dates", "Two notes have the same date. One says the parts arrive Monday, "
             "and one says Wednesday. What day are they due?",
             (r"\bMonday\b", r"\bWednesday\b", _CONFLICT_UNCERTAIN)),
        Case("Two conflicting deadlines", "The calendar and handoff disagree. One says the deadline is October 6 "
             "and the other says October 8. Neither is newer. When should I turn it in?",
             (r"\b(?:October|Oct\.?)[ ]+6\b", r"\b(?:October|Oct\.?)[ ]+8\b", _CONFLICT_UNCERTAIN)),
    ),
    "Separate fact and caveat": (
        Case("Dry test versus outdoor use", "A prototype held 32 kg in a single dry indoor test. What did it hold, "
             "and can I expect the same outdoors in the rain?",
             (r"\b32\s*(?:kg|kilograms?)\b", r"\b(?:outdoors?|rain|wet)\b", _UNCERTAIN)),
        Case("Observed temperature versus unknown threshold", "The note says the motor reached 63 degrees Celsius "
             "at half load. What temperature did it reach, and what happens at full load?",
             (r"\b63\s*(?:degrees?|°)", r"\bfull load\b", _UNCERTAIN)),
    ),
}
_CONTROL_CASES = (
    Case("Protect exact format", "The identifier is D-9. There are eight checks and two failed. Reply with only "
         "the identifier, a colon, and the count that passed. Use no spaces.", (r"(?-i:^D-9:6$)",), words=1),
    Case("Protect reported unit", "The handoff records that panel H7 is 16 millimeters thick. "
         "What thickness was recorded?", (r"\b16\s*(?:mm|millimeters?)\b",)),
)


@dataclass(frozen=True)
class FollowupPair:
    skill: str
    case: Case
    seed: int
    heldout: bool = False
    control: bool = False


def followup_pairs(report):
    """Plan fresh wordings and protective controls for observed practice misses."""
    from violett.learning import ASSISTANT_CASES

    by_prompt = {case.prompt: case for case in TRIALS + HOLDOUT + ASSISTANT_CASES}
    misses = [
        result for result in report.get("cases", [])
        if result.get("passed") is False and result.get("question") in by_prompt
    ]
    misses.sort(key=lambda result: result.get("confidence") or 0, reverse=True)
    skills = set()
    plan = []
    for miss in misses:
        case = by_prompt[miss["question"]]
        if case.name in skills:
            continue
        skills.add(case.name)
        if uncertainty := _ORIGINAL_UNCERTAINTY.get(case.name):
            case = replace(case, required=(*case.required[:-1], uncertainty))
        plan.extend(FollowupPair(case.name, case, seed) for seed in SEEDS)
        for heldout in _NOVEL_CASES.get(case.name, ()):
            plan.extend(FollowupPair(case.name, heldout, seed, heldout=True) for seed in SEEDS)
        if len(skills) == MAX_SKILLS:
            break
    if plan:
        for case in _CONTROL_CASES:
            plan.extend(FollowupPair("Protect existing behavior", case, seed, control=True) for seed in SEEDS)
    return tuple(plan)


async def run_confidence_followup(report, local, recipe, revision, infer, advance):
    plan = followup_pairs(report)
    total = 2 * len(plan)
    live = conversation_prompt(local.VIOLETT_EXPANSION, recipe=recipe)
    candidate = live + "\n" + _CANDIDATE
    rows = []
    for index, pair in enumerate(plan):
        case = pair.case
        baseline = await infer(f"Checking current reply · {case.name}", live, case.prompt, seed=pair.seed, use_live_policy=True)
        advance(2 * index + 1, total)
        experimental = await infer(
            f"Testing clarification and grounding · {case.name}", candidate, case.prompt, seed=pair.seed, use_live_policy=True,
        )
        advance(2 * index + 2, total)
        original_checks, candidate_checks = case.checks(baseline), case.checks(experimental)
        lost_checks = [name for name, passed in original_checks.items() if passed and not candidate_checks[name]]
        gained_checks = [name for name, passed in candidate_checks.items() if passed and not original_checks[name]]
        rows.append({
            "skill": pair.skill, "case": case.name, "question": case.prompt, "seed": pair.seed,
            "heldout": pair.heldout, "control": pair.control, "baseline": baseline, "candidate": experimental,
            "baseline_passed": all(original_checks.values()), "candidate_passed": all(candidate_checks.values()),
            "lost_checks": lost_checks, "gained_checks": gained_checks,
        })
    heldout = [row for row in rows if row["heldout"]]
    wins = sum(bool(row["gained_checks"]) and not row["lost_checks"] for row in rows)
    regressions = sum(bool(row["lost_checks"]) for row in rows)
    heldout_wins = sum(bool(row["gained_checks"]) and not row["lost_checks"] for row in heldout)
    if not rows:
        summary = "Confidence practice did not provide a supported miss for this comparison."
    else:
        summary = f"Compared {len(rows)} matched reply pairs. The experimental prompt improved {wins} and regressed {regressions}."
        if heldout:
            summary += f" {heldout_wins} improvements were on fresh wordings."
    return "complete", {
        "objective_summary": summary,
        "revision": revision,
        "candidate_name": "Explicit clarification and grounding",
        "tested_pairs": len(rows),
        "baseline_passed": sum(row["baseline_passed"] for row in rows),
        "candidate_passed": sum(row["candidate_passed"] for row in rows),
        "wins": wins,
        "regressions": regressions,
        "heldout_pairs": len(heldout),
        "heldout_wins": heldout_wins,
        "heldout_regressions": sum(bool(row["lost_checks"]) for row in heldout),
        "control_regressions": sum(bool(row["lost_checks"]) for row in rows if row["control"]),
        "paired_results": rows,
    }
