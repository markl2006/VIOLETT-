"""Account-specific activation of reviewed, declarative SKILL.md workflows."""

import hashlib
import json
import re
from collections.abc import Iterable, Mapping
from copy import deepcopy
from dataclasses import dataclass
from pathlib import Path

from .types import Intent, ToolCall, UserContext


@dataclass(frozen=True)
class Skill:
    name: str
    version: str
    intent: Intent
    calls: tuple[ToolCall, ...]

    def __post_init__(self) -> None:
        if not re.fullmatch(r"[a-z][a-z0-9-]{0,63}", self.name):
            raise ValueError("Invalid skill name")
        if not re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+", self.version):
            raise ValueError("Invalid skill version")
        if not 1 <= len(self.calls) <= 8:
            raise ValueError("A skill must contain one to eight calls")
        for call in self.calls:
            if not isinstance(call.name, str) or not isinstance(call.arguments, dict):
                raise TypeError("Invalid skill call")
            for key, value in call.arguments.items():
                if not isinstance(key, str) or type(value) not in (int, str, bool):
                    raise ValueError("Skill arguments must be named scalars")

    @property
    def key(self) -> str:
        return f"{self.name}@{self.version}"


def _unique(pairs: list[tuple[str, object]]) -> dict[str, object]:
    if len(dict(pairs)) != len(pairs):
        raise ValueError("Duplicate skill field")
    return dict(pairs)


def load_skill(path: Path, expected_sha256: str) -> Skill:
    """Read a reviewed file pinned by host configuration. No code or prose runs."""
    with path.open("rb") as stream:
        content = stream.read(65537)
    if len(content) > 65536 or hashlib.sha256(content).hexdigest() != expected_sha256:
        raise ValueError("Unrecognized skill package")
    text = content.decode("utf-8").replace("\r\n", "\n")
    header = re.match(r"---\nname: ([^\n]+)\ndescription: [^\n]+\n---\n", text)
    blocks = re.findall(r"^```json\n(.*?)\n```$", text, re.MULTILINE | re.DOTALL)
    if not header or len(blocks) != 1:
        raise ValueError("Expected a skill header and one JSON workflow")
    try:
        spec = json.loads(blocks[0], object_pairs_hook=_unique)
        if not isinstance(spec, dict) or spec.keys() != {"intent", "version", "calls"}:
            raise ValueError("Invalid workflow fields")
        return Skill(
            header[1],
            spec["version"],
            Intent(spec["intent"]),
            tuple(ToolCall(**step) for step in spec["calls"]),
        )
    except (RecursionError, TypeError) as exc:
        raise ValueError("Invalid skill workflow") from exc


class SkillRegistry:
    """The host selects active versions. A package cannot declare its own approval."""

    def __init__(self, approved: Mapping[str, Iterable[Skill]] | None = None) -> None:
        self._active: dict[tuple[str, str], Skill] = {}
        for uid, skills in (approved or {}).items():
            for skill in skills:
                key = (uid, skill.name)
                if key in self._active:
                    raise ValueError("Only one version may be active per account")
                self._active[key] = deepcopy(skill)

    def describe(self, user: UserContext, intent: Intent) -> tuple[str, ...]:
        return tuple(
            skill.key
            for (uid, _), skill in self._active.items()
            if uid == user.uid and skill.intent == intent
        )

    def select(self, user: UserContext, intent: Intent | None, text: str) -> Skill | None:
        command = text.strip().split()
        if len(command) != 2 or command[0] != "/skill":
            return None
        skill = self._active.get((user.uid, command[1]))
        if skill is None or (intent is not None and skill.intent != intent):
            return None
        # A ToolCall contains a mutable dict. Keep the approved copy private.
        return deepcopy(skill)
