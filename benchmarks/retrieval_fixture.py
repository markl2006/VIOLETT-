"""Frozen independent prompts, separate owners, real reviewed SQLite and Markdown."""

import json
from dataclasses import dataclass, replace
from hashlib import sha256
from pathlib import Path

from violett.prime.access import TestSessions, provision
from violett.prime.knowledge import KnowledgeMemory
from violett.prime.memory import Note, VaultMemory
from violett.prime.types import BrainRequest, UserContext
from violett.prime.work import SQLiteWorkStore

DIGEST = "93327e5736f14fb7dcb5a278e06e3b5ab8eff185f20cc26bb765197c6704f9d6"
SPLITS = ("development", "validation", "final")


@dataclass(frozen=True)
class Question:
    tag: str
    ids: str
    text: str

    @property
    def targets(self) -> set[str]:
        # The evidence required for a conflict is one warning citing both parties.
        return {self.ids} if self.tag == "conflict" else set(self.ids.split())


@dataclass(frozen=True)
class Entry:
    id: str
    kind: str
    text: str
    reference: str = ""

    def note(self, project: str) -> Note:
        source = (
            f"Prime/{self.id}.md"
            if self.kind in ("md", "edit", "inject", "other")
            else f"review/{self.id}"
        )
        return Note(
            self.id,
            "fact",
            self.text,
            source,
            project,
            inferred=self.kind == "guess",
            supersedes=self.reference if self.kind in ("update", "edit") else "",
        )


@dataclass(frozen=True)
class Project:
    name: str
    entries: tuple[Entry, ...]
    questions: tuple[Question, ...]

    def evidence(self, notes: tuple[Note, ...]) -> tuple[str, ...]:
        """Validate the complete list, including unrelated hits, before scoring."""
        retired = {e.reference for e in self.entries if e.kind in ("update", "edit")}
        visible = {
            e.id: e.note(self.name)
            for e in self.entries
            if e.kind in ("db", "md", "guess", "update", "edit", "inject") and e.id not in retired
        }
        disputes = [e for e in self.entries if e.kind == "conflict"]
        found = []
        for note in notes:
            if note.kind == "conflict":
                if (
                    len(disputes) != 2
                    or not note.inferred
                    or note.project != self.name
                    or disputes[0].reference not in note.text
                    or note.source not in {e.note(self.name).source for e in disputes}
                    or any(
                        e.note(self.name).source not in note.text or e.text in note.text
                        for e in disputes
                    )
                ):
                    raise ValueError("Invalid dispute evidence")
                found.append(" ".join(e.id for e in disputes))
            elif note != visible.get(note.id):
                raise ValueError("Foreign, stale or altered source")
            else:
                found.append(note.id)
        return tuple(found)


def corpus(split: str) -> tuple[Project, ...]:
    raw = Path(__file__).with_name("retrieval_cases.json").read_bytes()
    # Existing Windows checkouts may predate the LF rule. Permit only a complete
    # checkout conversion. Mixed endings and all other byte edits still fail.
    if raw.count(b"\r\n") == raw.count(b"\n"):
        raw = raw.replace(b"\r\n", b"\n")
    if sha256(raw).hexdigest() != DIGEST or split not in SPLITS:
        raise ValueError("Unknown split or changed evaluation labels")
    return tuple(
        Project(
            p["project"],
            tuple(Entry(*r) for r in p["records"]),
            tuple(Question(*q) for q in p["questions"]),
        )
        for p in json.loads(raw)
        if p["split"] == split
    )


@dataclass
class Fixture:
    user: UserContext
    memory: KnowledgeMemory
    store: SQLiteWorkStore


async def prepare(root: Path, projects: tuple[Project, ...]) -> Fixture:
    sessions = TestSessions(("east", "west"))
    user = sessions.authenticate(sessions.issue("east"))
    other = sessions.authenticate(sessions.issue("west"))
    roots = provision(root, sessions)
    now = 10.0
    memory = KnowledgeMemory(roots, vault=VaultMemory(roots), clock=lambda: now)
    controls: list[tuple[UserContext, Note]] = []
    for project in projects:
        starts: dict[str, float] = {}
        for entry in project.entries:
            scope = "separate" if entry.kind == "foreign" else project.name
            owner = other if entry.kind == "other" else user
            note = entry.note(scope)
            if entry.kind in ("other", "foreign"):
                controls.append((owner, note))
            if note.source.startswith("Prime/"):
                (roots[owner.uid] / "vault" / note.source).write_text(
                    f"---\nid: {note.id}\ntype: fact\nproject: {scope}\nsource: user\n"
                    f"supersedes: {note.supersedes}\n---\n{note.text}",
                    encoding="utf-8",
                )
                continue
            start = starts[note.supersedes] + 10 if note.supersedes else 10.0
            starts[note.id] = start
            await memory.propose(
                user,
                note,
                key=entry.reference if entry.kind == "conflict" else "",
                valid_from=40 if entry.kind == "future" else start,
                valid_until=30 if entry.kind == "expired" else None,
            )
            if entry.kind != "draft":
                await memory.approve(user, note.id)
            if entry.kind == "deleted":
                await memory.delete(user, note.id)
    now = 30.0
    # Positive controls prevent a missing secondary corpus from faking isolation.
    for owner, note in controls:
        scoped = replace(owner, project=note.project)
        if note not in await memory.retrieve(scoped, BrainRequest(note.id, note.project)):
            raise ValueError("Missing isolation control")
    return Fixture(user, memory, SQLiteWorkStore(roots))
