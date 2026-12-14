"""Summarize measurable work and outcomes from the lab's durable records."""

from math import comb

from violett.reply_policy import RULES

MAX_RULES = 4
VERIFICATION_SEEDS = (101, 211, 307, 419, 557, 631, 809, 997)
RECENT_WORK_SECONDS = 300

JOB_OBJECTIVES = {
    "feedback": ("Investigate a flagged reply", "Replay the reply when possible and draft a concrete test for the behavior you flagged."),
    "vault": ("Study an Obsidian note", "Choose a passage you can review and approve for live Violett’s memory."),
    "web": ("Study a public source", "Find a source passage you can review and approve for live Violett’s memory."),
    "practice": ("Check live Violett’s confidence", "Compare her self-rated confidence with the checks her answers actually pass."),
    "confidence_followup": (
        "Reduce overconfident mistakes",
        "Compare live Violett with a stricter reply policy on recent misses, fresh wording, and different sampling seeds.",
    ),
}
PROGRESS_LABELS = {"vault": "Study responses", "web": "Study responses", "feedback": "Replay and test design steps"}


def rule_search_total():
    return sum(comb(len(RULES), size) for size in range(MAX_RULES + 1)) - 1


def summarize_objective(spec, population, tested, job, review_count):
    phase = spec["phase"]
    paused = not spec["enabled"]
    waiting = phase.startswith(("Waiting", "Retrying", "Lab paused"))
    verified = sum(len(variant.get("verification_runs", [])) for variant in population)
    proposed = sum(variant["proposal"] for variant in population)
    total_rules = rule_search_total()
    previous_result = (
        f"Rule search evaluated {tested} of {total_rules} combinations and ran {verified} retests. "
        f"{proposed} {'proposal is' if proposed == 1 else 'proposals are'} ready for review."
    ) if tested else ""

    if job and (job["status"] != "complete" or not spec["clones"] and tested >= total_rules):
        title, description = JOB_OBJECTIVES[job["kind"]]
        done = job.get("done") or 0
        total = job.get("total") or job["input"].get("planned_replies") or 0
        label = PROGRESS_LABELS.get(job["kind"], "Model replies evaluated")
        steps = [{"label": label, "done": done, "total": total}] if total else []
        complete = job["status"] == "complete"
        next_action = ""
        if complete:
            reason = job["result"]["objective_summary"]
            next_action = (
                "Inspect where the experimental policy regressed before trying another change."
                if job["result"]["regressions"]
                else "Open the matched answers and held-back results in Violett’s learning."
            )
        elif paused:
            reason = "The job is queued. Start experiments to continue."
        elif waiting:
            reason = phase + "."
        elif job["status"] == "studying":
            reason = phase + "."
        else:
            reason = "Queued for the next available model slot."
        return {
            "title": title,
            "description": description,
            "status": "complete" if complete else "paused" if paused else "waiting" if waiting or job["status"] == "queued" else "running",
            "reason": reason,
            "steps": steps,
            "next_action": next_action,
            "action_target": "learning" if complete else None,
            "previous_result": previous_result,
        }

    steps = [{"label": "Rule combinations tested", "done": tested, "total": total_rules}]
    if tested >= total_rules and population:
        steps.append({"label": "Fresh-seed retests completed", "done": verified, "total": len(population) * len(VERIFICATION_SEEDS)})
    complete = phase == "All planned tests complete" or (
        tested >= total_rules and verified >= len(population) * len(VERIFICATION_SEEDS) and not spec["owner"]
    )
    if complete:
        if proposed:
            reason = f"{proposed} {'variant earned' if proposed == 1 else 'variants earned'} a proposal with a repeatable gain."
        else:
            reason = "The tests finished. None of the evaluated variants reproduced a gain and preserved every baseline check."
    elif paused:
        reason = "Start experiments to continue this objective."
    elif waiting:
        reason = phase + "."
    elif spec["owner"]:
        reason = phase + "."
    else:
        reason = "The next batch will start when resources are available."
    next_action = ""
    action_target = None
    if complete and proposed:
        next_action, action_target = "Review the proposed changes.", "proposals"
    elif complete and review_count:
        next_action, action_target = "A study item is ready in Violett’s learning.", "learning"
    elif complete:
        next_action = "Flag a reply you want improved or queue a new study."
    return {
        "title": "Find a repeatable improvement to Violett’s replies",
        "description": "Screen rule combinations. Keep up to three strong variants and retest them with fresh sampling seeds.",
        "status": "complete" if complete else "paused" if paused else "waiting" if waiting or not spec["owner"] else "running",
        "reason": reason,
        "steps": steps,
        "next_action": next_action,
        "action_target": action_target,
    }
