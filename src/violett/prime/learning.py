"""Derive private, review-only experience from durable checkpoints."""

from dataclasses import dataclass

from .types import Sensitivity, Status
from .work import Job


@dataclass(frozen=True)
class Experience:
    task_id: str
    objective: str
    skill: str
    successful_actions: tuple[str, ...]
    failed_approaches: tuple[str, ...]
    corrections: tuple[str, ...]
    evidence: tuple[str, ...]
    sources: tuple[str, ...]
    sensitivity: Sensitivity
    lesson: str
    proposal: str


def experiences(jobs: list[Job]) -> list[Experience]:
    """Count only fully verified workflows, keeping the original evidence in the board."""
    counts: dict[tuple[str, tuple[str, ...]], int] = {}
    records = []
    for job in reversed(jobs):
        steps = job.dialogue.steps
        calls = (
            tuple(s.call.name for s in steps if s.result)
            if steps
            else tuple(call.name for call in job.plan.calls)
        )
        if not calls and not steps:
            continue
        key = job.plan.skill, calls
        lesson = proposal = ""
        if job.status is Status.SUCCEEDED:
            counts[key] = counts.get(key, 0) + 1
            if counts[key] == 3:
                lesson = f"Three verified runs used {', '.join(calls)} in this order."
                proposal = (
                    f"Review improvements to {job.plan.skill}."
                    if job.plan.skill
                    else "Review this workflow as a skill candidate."
                )
        failure = tuple(f"{s.call.name}: {s.error}" for s in steps if s.error)
        if job.error and not any(s.error == job.error for s in steps):
            failure += (f"Step {len(job.results) + 1}: {job.error}",)
        records.append(
            Experience(
                job.id,
                job.request.text,
                job.plan.skill,
                calls[: len(job.results)],
                failure,
                job.corrections,
                tuple(job.results),
                job.sources,
                job.sensitivity,
                lesson,
                proposal,
            )
        )
    return records
