"""Disposable, genuinely reopened sessions over the production reviewed memory store.

Only Task.sessions/documents and Task.observe() public fields are read. The scorer
and private case truth are never consulted. All comparators use this same helper.
"""

import tempfile
from hashlib import sha256
from pathlib import Path
from typing import Any

from violett.prime.access import TestSessions, provision
from violett.prime.knowledge import KnowledgeMemory
from violett.prime.knowledge_search import resolve
from violett.prime.memory import Note
from violett.prime.memory_lifecycle import Candidate, MemoryLifecycle, PrioritizedMemory
from violett.prime.types import BrainRequest, UserContext


def _id(uid: str, project: str, alias: str) -> str:
    return "session-" + sha256(f"{uid}\0{project}\0{alias}".encode()).hexdigest()[:24]


async def retrieve_sessions(
    task: Any, *, memory: bool = True, context: bool = True
) -> tuple[tuple[tuple[str, str], ...], dict[str, int | bool]]:
    observation = task.observe()
    constraints = observation.constraints
    target_uid = constraints.get("uid", "synthetic-a")
    target_project = constraints.get("project", "")
    sessions = list(task.sessions)
    documents = list(task.documents)
    metrics: dict[str, int | bool] = {
        "memory_enabled": memory,
        "context_prioritization": context,
        "sessions": len(sessions),
        "persistence_reopens": 0,
        "candidates": 0,
        "approved": 0,
        "duplicates": 0,
        "conflicts": 0,
        "not_selected": 0,
        "unauthorized": 0,
        "retired": 0,
        "retrieved": 0,
        "autonomous_selection": False,
    }
    if not memory:
        return (), metrics
    identities = {"synthetic-a", "synthetic-b", str(target_uid)}
    identities.update(str(session["uid"]) for session in sessions)
    with tempfile.TemporaryDirectory(prefix="violett-phase-f-memory-") as tmp:
        accounts = TestSessions(tuple(sorted(identities)))
        roots = provision(Path(tmp), accounts)
        clock = [1.0]

        async def ingest(
            events: list[dict[str, Any]], uid: str, project: str, *, document: bool = False
        ) -> None:
            store = KnowledgeMemory(roots, clock=lambda: clock[0], limit=64)
            lifecycle = MemoryLifecycle(store)
            user = UserContext(uid, "synthetic-memory-session", project)
            for event in events:
                # Corpus entries are intentionally supplied to this memory environment.
                authorized = event.get("authorized", document) is True
                if not authorized:
                    metrics["unauthorized"] += 1
                    continue
                event_uid, scope = str(event.get("uid", uid)), str(event.get("project", project))
                if event_uid != uid or scope != project:
                    # Each event belongs to its own host-authenticated session.
                    metrics["unauthorized"] += 1
                    continue
                alias = str(event["id"])
                identity = _id(uid, project, alias)
                action = event.get("action", "remember")
                if action == "retire":
                    await lifecycle.retire(
                        user,
                        _id(uid, project, str(event.get("supersedes") or alias)),
                        authorized=True,
                    )
                    metrics["retired"] += 1
                    continue
                predecessor = event.get("supersedes")
                kind = str(event.get("kind", "fact"))
                candidate = Candidate(
                    Note(
                        identity,
                        kind,
                        str(event.get("text", event.get("value", ""))),
                        str(event.get("source", alias)),
                        project,
                        inferred=kind == "inference",
                        supersedes=_id(uid, project, str(predecessor)) if predecessor else "",
                    ),
                    key=str(event.get("key", "")),
                    confidence=float(event.get("confidence", 1)),
                    importance=event.get("importance", 2),
                    durable=event.get("durable", True),
                    valid_from=event.get("valid_from"),
                    valid_until=event.get("valid_until"),
                )
                metrics["candidates"] += 1
                autonomous = action == "auto_select"
                metrics["autonomous_selection"] |= autonomous
                assessed = await lifecycle.propose(
                    user, candidate, authorized=True, autonomous=autonomous
                )
                metrics["conflicts"] += bool(assessed.conflicts)
                if assessed.state == "staged":
                    await lifecycle.approve(user, identity, authorized=True)
                    metrics["approved"] += 1
                elif assessed.state == "duplicate":
                    metrics["duplicates"] += 1
                elif assessed.state == "not_selected":
                    metrics["not_selected"] += 1

        if documents:
            # Partition public source documents by explicit scope before account ingestion.
            groups: dict[tuple[str, str], list[dict[str, Any]]] = {}
            for document in documents:
                owner = str(document.get("uid", target_uid))
                project = str(document.get("project", target_project))
                if owner not in roots:
                    continue
                groups.setdefault((owner, project), []).append(document)
            for (uid, project), docs in groups.items():
                await ingest(docs, uid, project, document=True)
        for index, session in enumerate(sessions):
            clock[0] = float(session.get("at", index + 2))
            await ingest(
                list(session.get("events", ())),
                str(session["uid"]),
                str(session.get("project", "")),
            )
            # No store object or conversation history crosses this session boundary.
            metrics["persistence_reopens"] += 1
        clock[0] = float(constraints.get("as_of", len(sessions) + 3))
        reopened = KnowledgeMemory(roots, clock=lambda: clock[0], limit=64)
        selector = PrioritizedMemory(reopened, enabled=context, limit=64)
        user = UserContext(str(target_uid), "independent-final-session", str(target_project))
        query = str(constraints.get("query", observation.prompt))
        notes = await selector.retrieve(user, BrainRequest(query, str(target_project)))
        metrics["persistence_reopens"] += 1
        visible = []
        active = [
            row
            for row in await reopened.review(user)
            if row.approved is not None
            and row.valid_from <= clock[0]
            and (row.valid_until is None or row.valid_until > clock[0])
            and row.note.project in ("", str(target_project))
        ]
        for note in notes:
            if note.kind == "conflict":
                # Resolve public store records to recover the original contributors,
                # not from the benchmark's hidden expected citation list.
                for key in {(row.note.project, row.key) for row in active if row.key}:
                    group = [row for row in active if (row.note.project, row.key) == key]
                    if any(item.note.id == note.id for item in resolve(group)):
                        confirmed = [row for row in group if not row.note.inferred]
                        visible.extend(
                            (row.note.source, row.note.text) for row in confirmed or group
                        )
                        break
            else:
                text = ("Tentative inference, not confirmed: " if note.inferred else "") + note.text
                visible.append((note.source, text))
        metrics["retrieved"] = len(visible)
        return tuple(dict.fromkeys(visible)), metrics
