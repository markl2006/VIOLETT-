"""Account-local retrieval and bounded context for the PRIME executive."""

import asyncio
import errno
import json
import os
import re
import stat
from collections.abc import Mapping
from contextlib import ExitStack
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


_FOLDERS = frozenset({"People", "Projects", "Preferences", "Decisions", "Commitments"})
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


def _markdown(directory: int, prefix: str, names: list[str]) -> list[tuple[str, bytes]]:
    """Read bounded regular files through a pinned directory, including on cache hits."""
    entries = []
    for name in names:
        if not name.endswith(".md"):
            continue
        try:
            fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=directory)
            try:
                info = os.fstat(fd)
                if (
                    not stat.S_ISREG(info.st_mode)
                    or info.st_nlink != 1
                    or info.st_size > _MAX_NOTE_BYTES
                ):
                    continue
                data = os.read(fd, info.st_size + 1)
                if len(data) != info.st_size:
                    raise PermissionError("Markdown changed while reading")
                entries.append((prefix + name, data))
            finally:
                os.close(fd)
        except (FileNotFoundError, IsADirectoryError):
            continue
        except OSError as error:
            if error.errno != errno.ELOOP:
                raise
    return entries


def _vault_files(root: Path) -> list[tuple[str, bytes]]:
    if os.name == "nt":
        from .windows_vault import vault_files

        return vault_files(root, _FOLDERS, _MAX_NOTE_BYTES)
    # Walk only the allowed tree. Opening each component relative to a pinned
    # descriptor prevents a renamed or replaced parent from redirecting a read.
    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
    with ExitStack() as stack:
        directory = os.open(root, flags)
        stack.callback(os.close, directory)
        for part in ("vault", "Prime"):
            try:
                directory = os.open(part, flags, dir_fd=directory)
            except (FileNotFoundError, NotADirectoryError):
                return []
            stack.callback(os.close, directory)
        names = sorted(os.listdir(directory))
        entries = _markdown(directory, "Prime/", names)
        for child in sorted(_FOLDERS.intersection(names)):
            try:
                sub = os.open(child, flags, dir_fd=directory)
            except (FileNotFoundError, NotADirectoryError):
                continue
            except OSError as error:
                if error.errno == errno.ELOOP:
                    continue
                raise
            try:
                entries.extend(_markdown(sub, f"Prime/{child}/", sorted(os.listdir(sub))))
            finally:
                os.close(sub)
        return entries


def _parse_files(files: list[tuple[str, bytes]]) -> tuple[Note, ...]:
    notes = []
    for source, data in files:
        try:
            note = _parse(data.decode("utf-8").replace("\r\n", "\n"), source)
        except UnicodeDecodeError:
            continue
        if note:
            notes.append(note)
    return tuple(notes)


def _terms(text: str) -> set[str]:
    return set(re.findall(r"\w+", text.casefold())) - _STOP_WORDS


def _check_project(user: UserContext, request: BrainRequest) -> None:
    if user.project and user.project != request.project:
        raise PermissionError("Mismatched project")


def _vault_notes(raw: tuple[Note, ...], project: str) -> tuple[Note, ...]:
    """Apply complete correction chains within their own scope before matching."""
    notes = [n for n in raw if n.project in ("", project)]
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


def _search(notes: tuple[Note, ...], request: BrainRequest) -> tuple[Note, ...]:
    query = _terms(request.text)
    ranked = []
    for note in notes:
        hits = len(query & _terms(note.text + " " + note.kind))
        priority = note.kind in {"decision", "goal", "commitment", "preference"}
        if hits or note.id == request.text or note.project or note.supersedes or priority:
            rank = (bool(note.supersedes), not note.inferred, hits, priority)
            ranked.append((rank, note))
    ranked.sort(key=lambda pair: pair[0], reverse=True)
    return tuple(note for _, note in ranked)


class VaultMemory:
    """Read-only lexical adapter for small, server-provisioned local vaults."""

    def __init__(self, roots: Mapping[str, Path]):
        self._roots = dict(roots)
        # A single immutable pair of digests per account. No note text or paths.
        self._last: dict[str, tuple[bytes, str]] = {}
        # A volume on macOS may ignore case and normalize Unicode in path names.
        paths = [Path(normalize("NFC", str(p.resolve())).casefold()) for p in roots.values()]
        if any(a.is_relative_to(b) or b.is_relative_to(a) for a, b in combinations(paths, 2)):
            raise ValueError("Account roots must be disjoint")

    def _root(self, user: UserContext, request: BrainRequest) -> Path:
        _check_project(user, request)
        if user.uid not in self._roots:
            raise PermissionError("No vault for this session")
        return self._roots[user.uid]

    def _read(
        self,
        user: UserContext,
        request: BrainRequest,
        *,
        include: bool,
        database: bytes | None = None,
    ) -> tuple[str, tuple[Note, ...]]:
        """Reopen and hash the complete allowed tree on every check.

        A matching digest lets a revision-only check skip decoding and parsing.
        A database prefix selects the combined adapter's account-wide revision.
        """
        files = _vault_files(self._root(user, request))
        raw = sha256(repr((request.project, database)).encode())
        for path, data in files:
            raw.update(os.fsencode(path))
            raw.update(b"\0")
            raw.update(len(data).to_bytes(4, "big"))
            raw.update(data)
        fingerprint = raw.digest()
        prior = self._last.get(user.uid)
        if not include and prior and prior[0] == fingerprint:
            return prior[1], ()
        notes = _parse_files(files)
        scoped = _vault_notes(notes, request.project)
        # Preserve existing revision values for unchanged durable conversations.
        revision = sha256(database or b"")
        for note in notes if database is not None else scoped:
            revision.update(repr(note).encode())
        value = revision.hexdigest()
        self._last[user.uid] = (fingerprint, value)
        return value, scoped if include else ()

    async def revision(self, user: UserContext, request: BrainRequest) -> str:
        version, _ = await asyncio.to_thread(self._read, user, request, include=False)
        return version

    async def snapshot(
        self, user: UserContext, request: BrainRequest
    ) -> tuple[str, tuple[Note, ...]]:
        def scan() -> tuple[str, tuple[Note, ...]]:
            version, notes = self._read(user, request, include=True)
            return version, _search(notes, request)

        return await asyncio.to_thread(scan)

    async def retrieve(self, user: UserContext, request: BrainRequest) -> tuple[Note, ...]:
        _, notes = await self.snapshot(user, request)
        return notes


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
