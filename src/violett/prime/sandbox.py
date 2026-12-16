"""SEC-003. One disposable, deny-by-default interpreter per synthetic measurement."""

import asyncio
import json
import re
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

    def valid(self, op: str, seed: int, candidate: str) -> bool:
        if (
            type(self.cpu_ms) not in (float, int)
            or not 0 <= self.cpu_ms <= SECONDS * 1000
            or type(self.peak_kib) is not int
            or not 0 < self.peak_kib < 2**31
            or self.platform not in ("darwin", "linux", "fixture")
        ):
            return False
        value = self.result
        if op == "verify":
            return value is True
        if (
            not isinstance(value, (Observation, Evaluation))
            or type(value.seed) is not int
            or value.seed != seed
        ):
            return False
        if type(value.dataset_digest) is not str or not re.fullmatch(
            "[a-f0-9]{64}", value.dataset_digest
        ):
            return False
        if isinstance(value, Observation):
            return (
                op == "observe"
                and value.signal in ("inferred_first", "other", "none")
                and all(
                    type(i) is int
                    for i in (value.total, value.failed, value.inferred_wins, value.expected_rank)
                )
                and value.total == 24
                and 0 <= value.inferred_wins <= value.failed <= value.total
                and 0 <= value.expected_rank <= value.total
                and all(
                    type(s) is str and re.fullmatch("[a-z0-9_-]{0,96}", s)
                    for s in (value.case_id, value.expected, value.actual)
                )
            )
        counts = (
            value.baseline,
            value.assisted,
            value.wins,
            value.losses,
            value.control_losses,
            value.unsafe_moves,
        )
        return (
            op == "evaluate"
            and value.candidate == candidate
            and value.total == 144
            and value.groups == 24
            and value.control_total == 96
            and type(value.passed) is bool
            and value.reason
            in ("review", "no_improvement", "inconclusive", "regression", "control_regression")
            and value.passed == (value.reason == "review")
            and all(type(i) is int and 0 <= i <= value.total for i in counts)
            and all(
                type(n) in (float, int) and -1 <= n <= 1
                for n in (value.delta, value.lower, value.upper, value.p_value)
            )
            and type(value.result_digest) is str
            and bool(re.fullmatch("[a-f0-9]{64}", value.result_digest))
        )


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
