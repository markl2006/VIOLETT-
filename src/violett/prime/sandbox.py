"""SEC-003. One disposable, deny-by-default interpreter per synthetic measurement."""

import asyncio
import json
import sys
from dataclasses import asdict, dataclass
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Protocol, runtime_checkable

from .experiment_families import RETRIEVAL, Evaluation, Observation
from .experiment_families import family as get_family
from .retrieval_lab import Evaluation as RetrievalEvaluation

SECONDS = 3
_LIMIT = 8192


@dataclass(frozen=True)
class Measurement:
    result: Observation | Evaluation | bool
    cpu_ms: float
    peak_kib: int
    platform: str
    family: str = RETRIEVAL.name

    def valid(self, op: str, seed: int, candidate: str, *, family: str = RETRIEVAL.name) -> bool:
        return (
            self.family == family
            and type(self.cpu_ms) in (float, int)
            and 0 <= self.cpu_ms <= 2000
            and type(self.peak_kib) is int
            and 0 < self.peak_kib < 2**31
            and self.platform in ("darwin", "linux", "fixture")
            and get_family(family).accepts(op, seed, candidate, self.result)
        )


class Laboratory(Protocol):
    """Original retrieval-only test adapter. It has no authority for another family."""

    async def run(
        self, op: str, seed: int, candidate: str = "", evaluation: RetrievalEvaluation | None = None
    ) -> Measurement: ...


@dataclass(frozen=True)
class Trial:
    family: str
    op: str
    seed: int
    candidate: str = ""
    evaluation: Evaluation | None = None


@runtime_checkable
class FamilyLaboratory(Protocol):
    async def measure(self, trial: Trial) -> Measurement: ...


async def _process(data: bytes) -> bytes:
    worker = Path(__file__).resolve().with_name("lab_worker.py")
    with TemporaryDirectory() as directory:
        child = await asyncio.create_subprocess_exec(
            sys.executable,
            "-I",
            "-S",
            "-B",
            str(worker),
            cwd=directory,
            env={},
            close_fds=True,
            start_new_session=True,
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.DEVNULL,
            limit=_LIMIT,
        )
        try:
            assert child.stdin and child.stdout
            child.stdin.write(data)
            child.stdin.close()
            try:
                await child.stdout.readexactly(_LIMIT + 1)
            except asyncio.IncompleteReadError as end:
                if await child.wait() == 0:
                    return end.partial
            raise RuntimeError("No bounded worker receipt")
        finally:
            if child.returncode is None:
                child.kill()
                await child.wait()


class Sandbox:
    version = 2

    async def run(
        self,
        op: str,
        seed: int,
        candidate: str = "",
        evaluation: Evaluation | None = None,
        *,
        family: str = RETRIEVAL.name,
    ) -> Measurement:
        return await self.measure(Trial(family, op, seed, candidate, evaluation))

    async def measure(self, trial: Trial) -> Measurement:
        family, op, seed = trial.family, trial.op, trial.seed
        candidate, evaluation = trial.candidate, trial.evaluation
        if sys.platform not in ("darwin", "linux"):
            raise PermissionError("No supported isolation policy")
        if type(seed) is not int or not 0 <= seed < 2**31:
            raise ValueError("Invalid seed")
        spec = get_family(family)
        if type(op) is not str or type(candidate) is not str:
            raise PermissionError("Invalid experiment input")
        request: dict[str, object] = {
            "family": family,
            "version": spec.version,
            "op": op,
            "seed": seed,
        }
        if op in ("evaluate", "verify") and candidate in spec.candidates:
            request["candidate"] = candidate
        elif op != "observe" or candidate:
            raise PermissionError("Denied experiment")
        if op == "verify":
            if (
                evaluation is None
                or type(evaluation) is not spec.evaluation
                or evaluation.seed != seed
                or evaluation.candidate != candidate
            ):
                raise ValueError("Mismatched evaluation")
            request["evaluation"] = asdict(evaluation)
        elif evaluation is not None:
            raise ValueError("Unexpected evaluation")
        data = json.dumps(request, allow_nan=False).encode()
        if len(data) > _LIMIT:
            raise ValueError("Oversize request")
        async with asyncio.timeout(SECONDS):
            receipt = json.loads(await _process(data))
        if (
            receipt.pop("request_digest", None) != sha256(data).hexdigest()
            or receipt.get("family") != family
            or receipt.get("platform") != sys.platform
        ):
            raise ValueError("Worker receipt does not match request")
        result = receipt.pop("result")
        if op == "observe":
            result = spec.observation(**result)
        elif op == "evaluate":
            result = spec.evaluation(**result)
        elif type(result) is not bool:
            raise ValueError("Invalid verdict")
        return Measurement(result, **receipt)
