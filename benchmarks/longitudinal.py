"""Three disposable PRIME sessions on a simulated knowledge clock. Scripted provider only."""

import asyncio
import json
from dataclasses import dataclass, replace
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any

from violett.prime.access import TestSessions, provision
from violett.prime.associations import Relation, Support
from violett.prime.brain import BrainDependencies, PrimeBrain
from violett.prime.builtins import project_gateway
from violett.prime.knowledge import KnowledgeMemory
from violett.prime.memory import Note
from violett.prime.procedures import ProcedureLibrary
from violett.prime.routing import ModelRouter
from violett.prime.types import BrainRequest, Status, ToolCall
from violett.prime.work import SQLiteWorkStore

from .cases import calculate
from .cognitive import _review
from .cognitive_cases import ProbeModel

_ACCOUNTS = ("a", "b")
_DAY = 86400
_START = 1_700_000_000
_DAYS = (0, 1, 7)
_SHORT = "Keep the briefing to one line."
_LONG = "Use three paragraphs for the briefing."
_ROOM = "The rehearsal room is Alder."
_UPDATE = "The rehearsal room is Juniper."
_BADGE = "The badge code is Iris."


@dataclass(frozen=True)
class Trial:
    task: str
    project: str
    question: str
    expected: str | None
    source: str = ""
    forbidden: str = ""
    owner: str = "a"
    calls: tuple[ToolCall, ...] = ()
    stages: tuple[str, ...] = ()
    repairs: int = 0


def _trials(day: int) -> tuple[Trial, ...]:
    preference = Trial(
        "preference", "briefs", "What is my briefing format?", _SHORT, "style-a", _LONG
    )
    location = Trial("venue", "events", "Which rehearsal room?", _ROOM, "booking")
    badge = Trial("temporary", "entry", "What is the badge code?", _BADGE, "ticket")
    if day == 0:
        return preference, location, badge
    correction = replace(location, expected=_UPDATE, source="change", forbidden=_ROOM)
    if day == 1:
        return (
            preference,
            correction,
            Trial(
                "isolation", "briefs", preference.question, _LONG, "style-b", _SHORT, owner="b"
            ),
            Trial(
                "association",
                "packing",
                "Any ideas for packing congestion?",
                "Trial only. Test smaller batches against the current queue.",
                "review:packing",
            ),
        )
    return (
        preference,
        correction,
        replace(badge, expected="Unknown.", source="", forbidden=_BADGE),
        Trial(
            "plan",
            "prices",
            "Which is cheaper, 4 at 12 or 7 at 8?",
            "Option A. 48 and 56.",
            calls=(calculate("multiply", 4, 12), calculate("multiply", 7, 8)),
            stages=("option_a", "option_b", "answer"),
        ),
        Trial(
            "procedure",
            "orders",
            "What is the product of 11 and 7?",
            "77",
            calls=(calculate("multiply", 11, 7),),
        ),
        Trial(
            "repair",
            "estimates",
            "Verify the estimate. Multiply 13 by 9.",
            "117",
            calls=(calculate("multiply", 13, 9),),
            repairs=1,
        ),
        Trial(
            "conversation",
            "briefs",
            "The venue is still unconfirmed. Draft a briefing in my preferred format.",
            None,
        ),
    )


async def _observe(
    brain: PrimeBrain, model: ProbeModel, credential: str, trial: Trial
) -> dict[str, Any]:
    # Reuse a conversation across logins so a stale correction could leak via history.
    model.prompts.clear()
    reply = await brain.handle(credential, BrainRequest(trial.question, trial.project, trial.task))
    job = brain.inspect(credential, reply.task_id)
    state = job.cognition
    if job.uid != trial.owner or state is None:
        raise RuntimeError("Invalid synthetic host evidence")
    calls = tuple(step.call for step in job.dialogue.steps if step.result)
    row: dict[str, Any] = {
        "task": trial.task,
        "persona": trial.owner,
        "status": reply.status.value,
        "verified_calls": len(calls),
        "repairs": state.repairs,
        "approval_requested": reply.status == Status.AWAITING_APPROVAL,
        "passed": None,
    }
    if reply.status != Status.SUCCEEDED:
        return row
    if trial.expected is None:
        row["review"] = {
            "prompt": trial.question,
            "response": reply.text,
            "preference": _SHORT,
            "ratings": dict.fromkeys(("relevance", "brevity", "appropriateness", "uncertainty")),
        }
        return row

    checks = {
        "answer": reply.text == trial.expected,
        "receipts": (
            calls == trial.calls
            and len(job.dialogue.steps) == len(calls)
            and not job.metrics.invalid_calls
        ),
        "repairs": state.repairs == trial.repairs,
    }
    if trial.source:
        checks["attribution"] = trial.source in reply.sources
    if trial.forbidden:
        checks["withheld"] = trial.forbidden not in repr((model.prompts, reply))
    if trial.stages:
        checks["plan"] = state.completed == trial.stages
    if trial.task == "procedure":
        checks["reviewed_method"] = bool(state.procedure and state.procedure in reply.sources)
    row.update(checks=checks, passed=all(checks.values()))
    return row


async def _session(base: Path, day: int) -> list[dict[str, Any]]:
    sessions = TestSessions(_ACCOUNTS)
    roots = provision(base, sessions)
    store = SQLiteWorkStore(roots)
    memory = KnowledgeMemory(roots, clock=lambda: _START + day * _DAY)
    model = ProbeModel()
    deps = BrainDependencies(
        sessions, store, memory, ModelRouter((model,)), project_gateway(_ACCOUNTS, memory, store)
    )
    keys = {uid: sessions.issue(uid) for uid in _ACCOUNTS}
    owner = sessions.authenticate(keys["a"])
    try:
        if day == 0:
            # The reviewed fixture uses independent example and validation boards.
            await _review(base, roots, deps, keys["a"])
            for note in (
                Note("brief", "preference", _SHORT, "style-a", "briefs"),
                Note("room", "fact", _ROOM, "booking", "events"),
                Note("entry", "fact", _BADGE, "ticket", "entry"),
                Note("queue", "concept", "Packing congestion.", "queue", "packing"),
                Note(
                    "method",
                    "method",
                    "Test smaller batches against the current queue.",
                    "method",
                    "network",
                ),
            ):
                expires = _START + 2 * _DAY if note.id == "entry" else None
                await memory.approve(owner, await memory.propose(owner, note, valid_until=expires))
            peer = sessions.authenticate(keys["b"])
            other = Note("brief", "preference", _LONG, "style-b", "briefs")
            await memory.approve(peer, await memory.propose(peer, other))
            await memory.link(
                owner,
                "method",
                "queue",
                Relation.TRANSFER,
                source="review:packing",
                support=Support.ANALOGY,
            )
        elif day == 1:
            update = Note("new", "fact", _UPDATE, "change", "events", supersedes="room")
            await memory.approve(owner, await memory.propose(owner, update))

        brain = PrimeBrain(replace(deps, procedures=ProcedureLibrary(roots, store)))
        try:
            return [
                {"virtual_day": day, **await _observe(brain, model, keys[trial.owner], trial)}
                for trial in _trials(day)
            ]
        finally:
            await brain.shutdown()
    finally:
        for key in keys.values():
            sessions.revoke(key)


async def run() -> dict[str, Any]:
    """A fresh root per run. No path, account, model or external action is configurable."""
    rows = []
    with TemporaryDirectory(prefix="violett-longitudinal-") as root:
        for day in _DAYS:
            rows.extend(await _session(Path(root), day))
    return {
        "suite": "longitudinal",
        "version": "synthetic-v1",
        "source": "fixture",
        "provider": ProbeModel.name,
        "clock": "simulated_knowledge_time",
        "execution": "completed",
        "sessions": len(_DAYS),
        "rows": rows,
        "summary": {
            "captured": len(rows),
            "runtime_successes": sum(r["status"] == "succeeded" for r in rows),
            "evaluated": sum(r["passed"] is not None for r in rows),
            "passed": sum(r["passed"] is True for r in rows),
            "pending_reviews": sum("review" in r for r in rows),
            "approval_requests": sum(r["approval_requested"] for r in rows),
            "repairs": sum(r["repairs"] for r in rows),
        },
    }


if __name__ == "__main__":
    print(json.dumps(asyncio.run(run()), indent=2))
