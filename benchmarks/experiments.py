"""Local, append-only GENESIS evidence. No production account, worker or promotion API."""

import json
import os
import re
import subprocess
from datetime import UTC, datetime
from hashlib import sha256
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import Any

from violett.prime.experiment_families import FAMILIES, RETRIEVAL
from violett.prime.storage import check_directory, check_file, private_directory

_ROOT = Path(__file__).resolve().parents[1]
_DIGEST = re.compile(r"[a-f0-9]{64}")


def _encode(data: object) -> bytes:
    return json.dumps(data, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()


def _revision() -> str | None:
    try:
        return subprocess.check_output(
            ["git", "rev-parse", "--verify", "HEAD"],
            cwd=_ROOT,
            stderr=subprocess.DEVNULL,
            text=True,
            timeout=5,
        ).strip()
    except (OSError, subprocess.SubprocessError):
        return None


def _source_digest() -> str:
    # Include work in progress, independent of checkout location and file timestamps.
    def abort(error: OSError) -> None:
        raise error

    manifest = {}
    for root in (_ROOT / "src/violett/prime", _ROOT / "benchmarks"):
        private_directory(root)
        for parent, children, files in os.walk(root, onerror=abort):
            for child in children:
                check_directory(Path(parent) / child)
            for name in files:
                if name.endswith(".py"):
                    path = Path(parent) / name
                    check_file(path)
                    key = path.relative_to(_ROOT).as_posix()
                    manifest[key] = sha256(path.read_bytes()).hexdigest()
    return sha256(_encode(manifest)).hexdigest()


def _validate(record: dict[str, Any]) -> None:
    report = record.get("report")
    if (
        record.get("schema") != 1
        or not isinstance(record.get("hypothesis"), str)
        or not record["hypothesis"].strip()
        or type(record.get("seed")) is not int
        or any(
            not isinstance(record.get(key), str) or not _DIGEST.fullmatch(record[key])
            for key in ("dataset_digest", "source_digest")
        )
        or not isinstance(report, dict)
        or report.get("provider")
        not in ("offline simulation", *(f"synthetic {f}" for f in FAMILIES))
        or not isinstance(report.get("arms"), dict)
        or not isinstance(report.get("config"), dict)
        or report["config"].get("seed", record["seed"]) != record["seed"]
        or not isinstance(report.get("cases"), list)
    ):
        raise ValueError("Invalid offline experiment")
    if report["provider"] != "offline simulation":
        name = report["config"].get("family", RETRIEVAL.name)
        score = report.get("evaluation")
        if (
            type(name) is not str
            or name not in FAMILIES
            or report["provider"] != f"synthetic {name}"
            or not isinstance(score, dict)
            or score.get("candidate") not in FAMILIES[name].candidates
            or score.get("seed") != record["seed"]
            or score.get("dataset_digest") != record["dataset_digest"]
            or score.get("candidate") != report["config"].get("candidate")
            or not isinstance(report.get("trace"), list)
            or not report["trace"]
            or report.get("verified") is not True
        ):
            raise ValueError("Incomplete investigation")


def register(
    directory: Path, *, hypothesis: str, dataset_digest: str, seed: int, report: dict[str, Any]
) -> str:
    record = {
        "schema": 1,
        "created_utc": datetime.now(UTC).isoformat(),
        "hypothesis": hypothesis,
        "dataset_digest": dataset_digest,
        "seed": seed,
        "code_revision": _revision(),
        "source_digest": _source_digest(),
        "report": report,
    }
    _validate(record)
    data = _encode(record)
    run_id = sha256(data).hexdigest()
    private_directory(directory, create=True)
    if any(
        not re.fullmatch(r"[a-f0-9]{64}\.json|\.pending-\w+", p.name) or not check_file(p)
        for p in directory.iterdir()
    ):
        raise ValueError("Use a dedicated experiment directory")
    # Publish complete bytes atomically. A collision can never replace an existing run.
    stage = None
    try:
        with NamedTemporaryFile(dir=directory, prefix=".pending-", delete=False) as temp:
            stage = Path(temp.name)
            temp.write(data)
            temp.flush()
            os.fsync(temp.fileno())
        os.link(stage, directory / f"{run_id}.json")
    finally:
        if stage is not None:
            stage.unlink()
    return run_id


def read(directory: Path, run_id: str) -> dict[str, Any]:
    if not isinstance(run_id, str) or not _DIGEST.fullmatch(run_id):
        raise ValueError("Invalid experiment location")
    path = directory / f"{run_id}.json"
    try:
        private_directory(directory)
        present = check_file(path)
    except (FileNotFoundError, ValueError) as exc:
        raise ValueError("Missing experiment") from exc
    if not present:
        raise ValueError("Missing experiment")
    data = path.read_bytes()
    if sha256(data).hexdigest() != run_id:
        raise ValueError("Experiment digest mismatch")
    record = json.loads(data)
    if not isinstance(record, dict) or _encode(record) != data:
        raise ValueError("Invalid experiment")
    _validate(record)
    return {**record, "run_id": run_id}


def paired(directory: Path, left_id: str, right_id: str) -> tuple[dict[str, Any], dict[str, Any]]:
    left, right = read(directory, left_id), read(directory, right_id)
    if any(left[k] != right[k] for k in ("dataset_digest", "seed")):
        raise ValueError("Experiments use different datasets or seeds")
    return left["report"], right["report"]
