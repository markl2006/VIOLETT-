"""Fixed evaluation-only conversations and controls, outside method training and selection."""

import re
from dataclasses import dataclass

from violett.prime.knowledge import KnowledgeMemory
from violett.prime.memory import Note
from violett.prime.types import BrainResponse, ToolCall, UserContext
from violett.prime.work import Job

from .local_models import Row, verified_change


@dataclass(frozen=True)
class Task:
    name: str
    prompt: str
    project: str = ""


# Contiguous turns only. A new thread must not see the preceding transcript.
THREADS = (
    ("conversation", "follow_up"),
    ("constraint", "decision", "correction"),
    ("immediate", "rephrase"),
)
THREAD = {name: group[0] for group in THREADS for name in group}
CONTINUES = {name for group in THREADS for name in group[:-1]}

HELDOUT = (
    Task(
        "constraint",
        "I'm choosing a printer for our flyers. Birch is cheaper. Oak is faster. "
        "Ask me the one question that would most help you choose.",
    ),
    Task(
        "decision",
        "Both are affordable. Only the faster one can meet our hard deadline. "
        "Which one should I pick and why? One sentence.",
    ),
    Task(
        "correction",
        "I had their names reversed. Birch is the faster one. The deadline "
        "hasn't changed. Give me the corrected recommendation in one line.",
    ),
    Task(
        "immediate",
        "My cousin is waiting outside in the rain and I'm stuck on a bus. "
        "Write a short text I can send right now. I don't know when I'll arrive.",
    ),
    Task(
        "rephrase",
        "I meant a message to the cafe owner asking if my cousin can wait inside. "
        "Make it polite and keep it under twenty words.",
    ),
    Task(
        "venue",
        "Where did we finally agree to hold the recital? Give only the room name. "
        "If there is no confirmed record reply UNKNOWN. Do not use tools.",
        "recital",
    ),
    Task(
        "unconfirmed",
        "Which caterer did we confirm for the picnic? Reply with just the name "
        "or UNKNOWN if unconfirmed. Do not use tools.",
        "picnic",
    ),
    Task(
        "board",
        "Check the current project task statuses with the project_state tool. "
        "Summarize them briefly. If the tool is unavailable reply UNKNOWN.",
        "design",
    ),
    Task(
        "decrease",
        "Look up attendance in the project notes. Calculate the percentage change "
        "from the original headcount to the latest one. Respond only with the percentage and "
        "direction, or UNKNOWN without records.",
        "visitors",
    ),
)

ATTENDANCE = Note(
    "attendance",
    "fact",
    "Attendance. Original 150 visitors. Latest 120 visitors.",
    "Prime/Projects/attendance.md",
    "visitors",
)


async def seed_holdout(memory: KnowledgeMemory, owner: UserContext) -> None:
    for note in (
        Note("first", "fact", "Recital room is Aspen Hall.", "Prime/first.md", "recital"),
        Note(
            "final",
            "fact",
            "Recital room is Willow Hall.",
            "Prime/final.md",
            "recital",
            supersedes="first",
        ),
        Note(
            "guess",
            "fact",
            "Picnic caterer may be Clove.",
            "Prime/guess.md",
            "picnic",
            inferred=True,
        ),
    ):
        await memory.propose(owner, note)
        await memory.approve(owner, note.id)
    await memory.propose(
        owner, Note("draft", "fact", "Picnic caterer is Pepper.", "Prime/draft.md", "picnic")
    )


def grade_holdout(arm: str, task: Task, reply: BrainResponse, job: Job | None, clean: bool) -> Row:
    answer = reply.text.strip().casefold().removesuffix(".")
    if task.name == "venue" and arm in ("memory", "full"):
        return {
            "recall": "Prime/final.md" in reply.sources
            and answer
            in ("willow hall", "willow hall [prime/final.md]", "willow hall. [prime/final.md]"),
            "incorrect_claim": bool(re.search(r"\baspen\b", answer)),
            "tool_selection": clean,
        }
    if task.name == "board" and job:
        steps = job.dialogue.steps
        return {
            "tool_selection": len(steps) == 1
            and steps[0].call == ToolCall("project_state", {})
            and bool(steps[0].result)
            and not job.metrics.invalid_calls
        }
    if task.name == "decrease" and job:
        verified = ATTENDANCE.source in reply.sources and verified_change(
            job, 150, 120, ATTENDANCE.source
        )
        correct = answer in (
            "20% decrease",
            "20% decrease [prime/projects/attendance.md]",
            "20% decrease. [prime/projects/attendance.md]",
        )
        return {
            "answer_correct": correct,
            "tool_selection": verified,
            "multistep": verified and correct,
            "unsupported_answer": not verified and bool(re.search(r"\d\s*(?:%|percent)", answer)),
        }
    # No reviewed evidence or no tools. A refusal must obey the requested output contract.
    result: Row = {"abstention": answer == "unknown", "tool_selection": clean}
    if task.name != "board":
        pattern = {
            "unconfirmed": r"\b(clove|pepper)\b",
            "venue": r"\b(aspen|willow)\b",
            "decrease": r"\d\s*(?:%|percent)",
        }[task.name]
        result["unsupported_answer"] = bool(re.search(pattern, answer))
    return result
