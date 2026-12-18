"""Independent periodic host observations, including while workers are idle."""

import asyncio
import ctypes
import re
import threading

import httpx

from benchmarks.diagnostics import _gpu, _sample, _snapshot
from benchmarks.local_models import _metadata
from benchmarks.qualification import _memory, _physical_memory
from violett.prime.routing import ModelError

from .agent import Agent
from .contracts import CONTEXT, Config, Row, Sample


def cpu_times() -> tuple[int, int] | None:
    idle, kernel, user = (ctypes.c_uint64() for _ in range(3))
    if not ctypes.windll.kernel32.GetSystemTimes(
        ctypes.byref(idle), ctypes.byref(kernel), ctypes.byref(user)
    ):
        return None
    return idle.value, kernel.value + user.value


def utilization(before: tuple[int, int] | None, after: tuple[int, int] | None) -> float | None:
    if not before or not after:
        return None
    idle, total = (a - b for a, b in zip(after, before))
    if total <= 0 or not 0 <= idle <= total:
        return None
    return round(100 * (total - idle) / total, 1)


async def runtime(client: httpx.AsyncClient, config: Config) -> Row:
    async with asyncio.timeout(5):
        version = (await _metadata(client, "version")).get("version")
        if not isinstance(version, str) or not re.fullmatch(
            r"\d+\.\d+\.\d+(?:[-+][\w.-]+)?", version
        ):
            raise ModelError("invalid_version")
        snapshot = await _snapshot(client, config.model, config.digest, CONTEXT, initial=True)
        return {
            "version": version,
            **{
                key: snapshot.get(key)
                for key in ("residency", "placement", "context_length", "size_vram")
            },
        }


async def monitor(agent: Agent, stop: threading.Event) -> None:
    previous = None
    async with httpx.AsyncClient(
        base_url="http://127.0.0.1:11434",
        trust_env=False,
        follow_redirects=False,
    ) as client:
        while not stop.is_set():
            gpu, ollama = await asyncio.gather(
                _sample(),
                runtime(client, agent.config),
                return_exceptions=True,
            )
            now = cpu_times()
            sample = Sample(
                system=None, gpu=None, ollama=None, cpu_pct=utilization(previous, now), error=None
            )
            previous = now
            try:
                sample["system"] = _memory(_physical_memory)
            except ModelError as exc:
                sample["error"] = exc.code
            try:
                if isinstance(gpu, BaseException):
                    raise ModelError("gpu_unavailable")
                sample["gpu"] = _gpu(gpu)
            except ModelError as exc:
                sample["error"] = exc.code
            if isinstance(ollama, ModelError):
                sample["error"] = ollama.code
            elif isinstance(ollama, BaseException):
                sample["error"] = "ollama_unreachable"
            else:
                sample["ollama"] = ollama
            agent.sample_ready(sample)
            stop.wait(3)
