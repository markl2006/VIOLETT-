"""Account-local retrieval and bounded context for the PRIME executive."""

import asyncio
import json
import os
import re
import stat
from collections.abc import Mapping
from dataclasses import dataclass, replace
from hashlib import sha256
from itertools import combinations
from pathlib import Path
from typing import Protocol
from unicodedata import normalize

from .types import BrainRequest, Sensitivity, UserContext


@dataclass(frozen=True)
class Note:
    id: str
    kind: str
    text: str
    source: str
    project: str = ""
    sensitivity: Sensitivity = Sensitivity.P2
    inferred: bool = False
    supersedes: str = ""


class Memory(Protocol):
    """Return active claims only, with confirmed corrections resolved before ranking."""

    async def retrieve(self, user: UserContext, request: BrainRequest) -> tuple[Note, ...]: ...


@dataclass(frozen=True)
class Context:
    text: str
    sources: tuple[str, ...]
    sensitivity: Sensitivity
    corrections: tuple[str, ...]


_FOLDERS = {
    Path("."): {"vault"},
    Path("vault"): {"Prime"},
    Path("vault/Prime"): {"People", "Projects", "Preferences", "Decisions", "Commitments"},
}
_MAX_NOTE_BYTES = 64 * 1024
_STOP_WORDS = frozenset(
    ["a", "an", "and", "are", "do", "for", "how", "i", "is", "my", "of", "the", "to", "what"]
)


def _parse(markdown: str, source: str) -> Note | None:
    """Read the fixture vault's flat key/value frontmatter, without evaluating YAML."""
    head, separator, body = markdown.partition("\n---\n")
    if not separator or not head.startswith("---\n") or not body.strip():
        return None
    fields: dict[str, str] = {}
    for line in head.splitlines()[1:]:
        key, colon, value = line.partition(":")
        if not colon or key in fields:
            return None
        fields[key] = value.strip()
    if not fields.get("id") or not fields.get("type"):
        return None
    heading = re.search(r"^# (.+)$", body, re.MULTILINE)
    if heading:
        source += "#" + heading.group(1).strip()
    status = fields.get("status", "confirmed")
    if status not in {"confirmed", "inferred"}:
        return None
    confirmed = fields.get("source") == "user" and status == "confirmed"
    return Note(
        id=fields["id"],
        kind=fields["type"],
        text=body.strip(),
        source=source,
        project=fields.get("project", ""),
        sensitivity=Sensitivity.__members__.get(fields.get("sensitivity", ""), Sensitivity.P2),
        inferred=not confirmed,
        supersedes=fields.get("supersedes", "") if confirmed else "",
    )


def _read_notes(root: Path) -> list[Note]:
    # On macOS, keep the walk and file opens relative to pinned directory
    # descriptors. A concurrent symlink swap cannot redirect a read.
    notes = []
    for folder, children, files, directory in os.fwalk(root, follow_symlinks=False):
        relative = Path(folder).relative_to(root)
        children[:] = sorted(_FOLDERS.get(relative, set()).intersection(children))
        if not relative.is_relative_to("vault/Prime"):
            continue
        for name in sorted(files):
            if not name.endswith(".md"):
                continue
            try:
                flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
                with os.fdopen(os.open(name, flags, dir_fd=directory), "rb") as stream:
                    info = os.fstat(stream.fileno())
                    if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
                        continue
                    data = stream.read(_MAX_NOTE_BYTES + 1)
                if len(data) <= _MAX_NOTE_BYTES:
                    path = relative.relative_to("vault") / name
                    note = _parse(data.decode("utf-8").replace("\r\n", "\n"), path.as_posix())
                    if note:
                        notes.append(note)
            except (OSError, UnicodeDecodeError):
                continue
    return notes


def _terms(text: str) -> set[str]:
    return set(re.findall(r"\w+", text.casefold())) - _STOP_WORDS


def _check_project(user: UserContext, request: BrainRequest) -> None:
    if user.project and user.project != request.project:
        raise PermissionError("Mismatched project")


def _vault_notes(root: Path, project: str) -> tuple[Note, ...]:
    """Apply complete correction chains within their own scope before matching."""
    notes = [n for n in _read_notes(root) if n.project in ("", project)]
    present = {(n.project, n.id) for n in notes}
    retired = {(n.project, n.supersedes) for n in notes if n.supersedes}
    active = []
    for note in notes:
        if (note.project, note.id) in retired:
            continue
        # Unresolved references cannot claim correction priority over a record
        # from another project or the separate reviewed knowledge database.
        if note.supersedes and (note.project, note.supersedes) not in present:
            note = replace(note, supersedes="")
        active.append(note)
    return tuple(active)


def _vault_revision(root: Path, project: str) -> str:
    # A user may edit in place, delete a note or restore an old modification time.
    # Hash the parsed view, including source anchors and trust labels, on every check.
    digest = sha256()
    for note in _vault_notes(root, project):
        digest.update(repr(note).encode())
    return digest.hexdigest()


def _search(root: Path, request: BrainRequest) -> tuple[Note, ...]:
    query = _terms(request.text)
    ranked = []
    for note in _vault_notes(root, request.project):
        hits = len(query & _terms(note.text + " " + note.kind))
        priority = note.kind in {"decision", "goal", "commitment", "preference"}
        if hits or note.id == request.text or note.project or note.supersedes or priority:
            rank = (bool(note.supersedes), not note.inferred, hits, priority)
            ranked.append((rank, note))
    ranked.sort(key=lambda pair: pair[0], reverse=True)
    return tuple(note for _, note in ranked)


class VaultMemory:
    """Read-only lexical adapter for small, server-provisioned macOS test vaults."""

    def __init__(self, roots: Mapping[str, Path]):
        self._roots = dict(roots)
        # A volume on macOS may ignore case and normalize Unicode in path names.
        paths = [Path(normalize("NFC", str(p.resolve())).casefold()) for p in roots.values()]
        if any(a.is_relative_to(b) or b.is_relative_to(a) for a, b in combinations(paths, 2)):
            raise ValueError("Account roots must be disjoint")

    def _root(self, user: UserContext, request: BrainRequest) -> Path:
        _check_project(user, request)
        if user.uid not in self._roots:
            raise PermissionError("No vault for this session")
        return self._roots[user.uid]

    async def revision(self, user: UserContext, request: BrainRequest) -> str:
        return await asyncio.to_thread(_vault_revision, self._root(user, request), request.project)

    async def retrieve(self, user: UserContext, request: BrainRequest) -> tuple[Note, ...]:
        return await asyncio.to_thread(_search, self._root(user, request), request)


def assemble(
    notes: tuple[Note, ...], history: tuple[str, ...], pending: tuple[str, ...], budget: int
) -> Context:
    """Pack whole records in priority order. History and checkpoints are newest first."""
    lines: list[str] = []
    sources: list[str] = []
    corrections: list[str] = []
    sensitivity = Sensitivity.P0

    def include(record: dict[str, str], classification: Sensitivity) -> bool:
        nonlocal budget, sensitivity
        line = json.dumps(record, ensure_ascii=False, separators=(",", ":"))
        size = len(line.encode("utf-8")) + bool(lines)
        if size > budget:
            return False
        lines.append(line)
        budget -= size
        sensitivity = max(sensitivity, classification)
        return True

    def add_note(note: Note) -> None:
        record = {
            "kind": note.kind,
            "status": "inferred" if note.inferred else "confirmed",
            "text": note.text,
            "source": note.source,
        }
        if note.supersedes:
            record["supersedes"] = note.supersedes
        if include(record, note.sensitivity):
            sources.append(note.source)
            if note.supersedes:
                corrections.append(f"{note.source} supersedes {note.supersedes}")

    for note in notes:
        if note.supersedes:
            add_note(note)
    for checkpoint in pending:
        include({"pending": checkpoint}, Sensitivity.P2)
    for note in notes:
        if not note.supersedes:
            add_note(note)
    # Raw turns lack claim IDs, so they cannot safely be merged with revisions.
    # Keep them in the durable transcript, outside the model's working context.
    if not any(note.supersedes for note in notes):
        for turn in history:
            if not include({"exchange": turn}, Sensitivity.P2):
                break
    return Context("\n".join(lines), tuple(sources), sensitivity, tuple(corrections))
