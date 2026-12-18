"""Pinned, offline-only Lab smoke suites. No download, custom data or plugin hooks."""

import json
from hashlib import sha256
from pathlib import Path

from .scoring import Case, ifeval, mmlu_pro

__all__ = ["Case", "load", "manifest"]

_ROOT = Path(__file__).resolve().parent
_CATALOG_SHA256 = "2d04ed309a9d7cd016db2a6de8502aca5a133d7a25609d9b8a70aa0d0abf4efe"
_ADAPTERS = {"ifeval": ("ifeval.json", ifeval), "mmlu_pro": ("mmlu_pro.json", mmlu_pro)}


def _verified(filename: str, expected: str) -> bytes:
    path = _ROOT / filename
    if path.is_symlink() or not path.is_file():
        raise ValueError("Missing smoke asset")
    with path.open("rb") as file:
        data = file.read(65537)
    # Git can convert JSON files to CRLF on Windows.
    raw = data.replace(b"\r\n", b"\n")
    if len(data) > 65536 or sha256(raw).hexdigest() != expected:
        raise ValueError("Smoke asset fingerprint mismatch")
    return raw


def _read(suite: str) -> tuple[dict[str, str], tuple[Case, ...]]:
    if type(suite) is not str or suite not in _ADAPTERS:
        raise ValueError("Unknown smoke suite")
    filename, build = _ADAPTERS[suite]
    catalog = json.loads(_verified("manifests.json", _CATALOG_SHA256))
    info = catalog[suite]
    _verified("scoring.py", info["scorer_sha256"])
    rows = json.loads(_verified(filename, info["dataset_sha256"]))["rows"]
    cases = tuple(build(row) for row in rows)
    if not cases or len({case.task for case in cases}) != len(cases):
        raise ValueError("Empty or duplicated smoke set")
    prompts = json.dumps([case.prompt for case in cases], ensure_ascii=False, separators=(",", ":"))
    if sha256(prompts.encode()).hexdigest() != info["prompt_sha256"]:
        raise ValueError("Smoke prompt fingerprint mismatch")
    return info, cases


def load(suite: str, *, category: str | None = None) -> tuple[Case, ...]:
    """Return the approved order. Category slicing is for offline analysis only."""
    _, cases = _read(suite)
    if category is None:
        return cases
    selected = tuple(case for case in cases if case.category == category)
    if not selected:
        raise ValueError("Unknown smoke category")
    return selected


def manifest(suite: str) -> dict[str, str]:
    """Verify all inputs again before exposing protocol metadata."""
    return _read(suite)[0]
