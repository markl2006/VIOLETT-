"""SEC-003. One disposable, deny-by-default interpreter per synthetic measurement."""

import asyncio
import json
import sys
from dataclasses import asdict, dataclass
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Protocol

from .retrieval_lab import CANDIDATES, Evaluation, Observation

SECONDS = 3
_LIMIT = 8192


@dataclass(frozen=True)
class Measurement:
    result: Observation | Evaluation | bool
    cpu_ms: float
    peak_kib: int
    platform: str


class Laboratory(Protocol):
    async def run(
        self, op: str, seed: int, candidate: str = "", evaluation: Evaluation | None = None
    ) -> Measurement: ...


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
    version = 1

    async def run(
        self, op: str, seed: int, candidate: str = "", evaluation: Evaluation | None = None
    ) -> Measurement:
        if sys.platform not in ("darwin", "linux"):
            raise PermissionError("No supported isolation policy")
        if type(seed) is not int or not 0 <= seed < 2**31:
            raise ValueError("Invalid seed")
        request: dict[str, object] = {"op": op, "seed": seed}
        if op in ("evaluate", "verify") and candidate in CANDIDATES:
            request["candidate"] = candidate
        elif op != "observe" or candidate:
            raise PermissionError("Denied experiment")
        if op == "verify":
            if (
                type(evaluation) is not Evaluation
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
        result = receipt.pop("result")
        if op == "observe":
            result = Observation(**result)
        elif op == "evaluate":
            result = Evaluation(**result)
        elif type(result) is not bool:
            raise ValueError("Invalid verdict")
        return Measurement(result, **receipt)
