"""Qualify one installed local Qwen, or independently check the synthetic investigation lab."""

import argparse
import asyncio
import json
import os
import re
import subprocess
import sys
from collections.abc import AsyncGenerator, Awaitable, Callable, Mapping, Sequence
from contextlib import aclosing, asynccontextmanager
from datetime import UTC, datetime
from pathlib import Path, PureWindowsPath
from typing import Any

import httpx

from violett.prime.ollama import OllamaProvider, ThinkingMode
from violett.prime.routing import ModelError

from . import lab_trace
from .diagnostics_prime import exercise
from .local_models import _fingerprint, _metadata

Row = dict[str, Any]


def _windows_gpu_environment(source: Mapping[str, str]) -> dict[str, str]:
    """Supply the Windows and native Program Files locations used by NVML.

    On the RTX 5080 / 621.01 reproduction, adding either ProgramFiles or
    ProgramW6432 to SystemRoot restored telemetry. Profile, cache, temporary
    and other process variables were unnecessary and remain excluded.
    """
    values = {key.upper(): value for key, value in source.items()}

    def directory(value: str) -> str:
        path = PureWindowsPath(value)
        if (
            not path.is_absolute()
            or len(path.drive) != 2
            or path.drive[1] != ":"
            or ".." in path.parts
            or any(char in value for char in ";%\0")
            or any(":" in part for part in path.parts[1:])
        ):
            raise ModelError("gpu_unavailable")
        return str(path)

    root = directory(values.get("SYSTEMROOT", r"C:\Windows"))
    drive = PureWindowsPath(root).drive
    programs = directory(values.get("PROGRAMFILES", drive + r"\Program Files"))
    env = {
        "SystemRoot": root,
        "ProgramFiles": programs,
        "ProgramW6432": directory(values.get("PROGRAMW6432", programs)),
    }
    return env


def _gpu_command() -> tuple[Path, dict[str, str]]:
    env = {"SystemRoot": os.environ.get("SystemRoot", r"C:\Windows")}
    executable = Path("/usr/bin/nvidia-smi")
    if sys.platform == "win32":
        env = _windows_gpu_environment(os.environ)
        executable = Path(env["SystemRoot"]) / "System32" / "nvidia-smi.exe"
        if not executable.is_file():
            executable = Path(env["ProgramW6432"]) / "NVIDIA Corporation/NVSMI/nvidia-smi.exe"
        # The executable and DLL search directories come only from the selected
        # installation and Windows. Do not pass the caller's PATH or checkout.
        env["PATH"] = str(Path(env["SystemRoot"]) / "System32")
        if executable.parent != Path(env["PATH"]):
            env["PATH"] += ";" + str(executable.parent)
    if not executable.is_absolute():
        raise ModelError("gpu_unavailable")
    return executable, env


async def _sample() -> str:
    """Use only the installed system utility. Never search the checkout or PATH."""
    executable, env = _gpu_command()
    try:
        result = await asyncio.to_thread(
            subprocess.run,
            [
                str(executable),
                "--query-gpu=name,driver_version,memory.total,memory.free,utilization.gpu",
                "--format=csv,noheader,nounits",
            ],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            env=env,
            cwd=executable.parent,
            text=True,
            timeout=5,
            check=True,
        )
    except (OSError, subprocess.SubprocessError, UnicodeError):
        raise ModelError("gpu_unavailable") from None
    if not isinstance(result.stdout, str):
        raise ModelError("gpu_unavailable")
    return result.stdout


def _gpu(raw: str) -> Row:
    match = re.fullmatch(
        r"(NVIDIA GeForce RTX 5080), *([0-9]+(?:\.[0-9]+)+), *([0-9]+), *([0-9]+)(?:, *([0-9]+))?",
        raw.strip(),
    )
    if not match:
        raise ModelError("expected_one_rtx_5080")
    total, free = int(match[3]), int(match[4])
    if not 15000 <= total <= 16384 or not 0 < free <= total:
        raise ModelError("invalid_or_unavailable_vram")
    utilization = int(match[5]) if match[5] is not None else None
    if utilization is not None and utilization > 100:
        raise ModelError("invalid_gpu_utilization")
    return {
        "name": match[1],
        "driver": match[2],
        "total_mib": total,
        "free_mib": free,
        "utilization_pct": utilization,
    }


def _reconcile(placement: Row, gpu: Row, initial: Row | None = None) -> None:
    """Ollama reports bytes. The independent, device-wide sample rounds to whole MiB."""
    if initial is not None and any(
        gpu[key] != initial[key] for key in ("name", "driver", "total_mib")
    ):
        raise ModelError("gpu_changed")
    if initial is None and placement["residency"] == "cold":
        return
    if initial is not None and placement["residency"] != "warm":
        raise ModelError("loaded_context_mismatch")
    if placement["placement"] != "gpu":
        raise ModelError("cpu_offload")
    # The two integer counters can lose a MiB to rounding. A provider estimate
    # larger than all accounted device memory cannot establish full residency.
    total = gpu["total_mib"]
    used = total - gpu["free_mib"]
    if placement["size_vram"] > min(total, used + 1) * (1 << 20):
        raise ModelError("inconsistent_vram")


def _models(response: Row) -> list[Row]:
    rows = response.get("models")
    if not isinstance(rows, list) or not all(
        isinstance(row, dict)
        and isinstance(row.get("name"), str)
        and isinstance(row.get("digest"), str)
        for row in rows
    ):
        raise ModelError("invalid_inventory")
    return rows


async def _snapshot(
    client: httpx.AsyncClient,
    name: str,
    digest: str,
    context: int,
    *,
    initial: bool = False,
    exclusive: bool = False,
    require_tag: bool = False,
) -> Row:
    tags = [m for m in _models(await _metadata(client, "tags")) if m.get("name") == name]
    if len(tags) != 1:
        raise ModelError("missing_or_ambiguous_tag")
    if tags[0].get("digest") != digest:
        raise ModelError("digest_mismatch")
    resident = _models(await _metadata(client, "ps"))
    if any(m["name"] == name and m["digest"] != digest for m in resident):
        raise ModelError("resident_digest_mismatch")
    matches = [m for m in resident if m["digest"] == digest]
    # A cold start must not displace another resident model. Also check
    # subsequent snapshots in case another client starts using Ollama.
    if exclusive and len(matches) != len(resident):
        raise ModelError("competing_model_resident")
    if initial and not matches:
        return {"residency": "cold"}
    if len(matches) != 1:
        raise ModelError("unconfirmed_model_residency")
    model = matches[0]
    if require_tag and model["name"] != name:
        raise ModelError("invalid_model")
    size, gpu, window = (model.get(k) for k in ("size", "size_vram", "context_length"))
    if (
        type(size) is not int
        or type(gpu) is not int
        or type(window) is not int
        or not 0 <= gpu <= size
        or size <= 0
        or window <= 0
    ):
        raise ModelError("invalid_placement")
    if exclusive and window != context:
        raise ModelError("loaded_context_mismatch")
    return {
        "size": size,
        "size_vram": gpu,
        "context_length": window,
        "residency": "warm" if window == context else "other_context",
        "placement": "gpu" if size == gpu else "mixed" if gpu else "cpu",
    }


def model_details(
    info: Row, provider: OllamaProvider, quantization: str, *, mode: ThinkingMode | None = None
) -> Row:
    """Extract the same declared identity from a cold probe or chat preflight."""
    if info["details"]["quantization_level"] != quantization:
        raise ModelError("quantization_mismatch")
    caps = info.get("capabilities")
    architecture = info["model_info"]["general.architecture"]
    if not (
        isinstance(caps, list)
        and "tools" in caps
        and "completion" in caps
        and isinstance(architecture, str)
        and architecture.startswith("qwen")
    ):
        raise ModelError("unsupported_model")
    limit = info["model_info"].get(f"{architecture}.context_length")
    if type(limit) is not int or limit < provider.context:
        raise ModelError("unsupported_context")
    mode = mode or provider.thinking_mode(info, requested=provider.allow_thinking)
    details = {
        "tag": provider.model,
        "context": provider.context,
        "advertised_context": limit,
        "quantization": quantization,
        "thinking": mode.enabled,
        "template_sha256": _fingerprint(info.get("template")),
        "parameters_sha256": _fingerprint(info.get("parameters")),
    }
    if provider.deterministic:
        details.update(thinking_capable=mode.capable, thinking_default=mode.default)
    return details


Probe = Callable[[], Awaitable[Row]]
GPUReader = Callable[[], Awaitable[str]]


@asynccontextmanager
async def monitor(
    provider: OllamaProvider,
    digest: str,
    checks: Row,
    *,
    live: bool,
    quantization: str,
    sample: GPUReader | None,
    exclusive: bool = False,
    cold_start: bool = False,
) -> AsyncGenerator[Probe, None]:
    """Share fail-closed inventory and hardware checks with the paired benchmark."""
    injected = provider.transport is not None or sample is not None
    if live is not True or injected and (provider.transport is None or sample is None):
        raise ModelError("explicit_live_or_complete_fixture_required")
    read_gpu = sample or _sample
    name = provider.model
    thinking_benchmark = (
        cold_start and exclusive and provider.deterministic and provider.context == 65536
    )
    if (
        provider.token
        or not provider.url.startswith("http:")
        or (provider.allow_thinking and not thinking_benchmark)
    ):
        raise ModelError("require_token_free_loopback_without_thinking")
    if ":" not in name or (provider.context not in (8192, 16384, 32768) and not thinking_benchmark):
        raise ModelError("invalid_model_tag_or_context")
    if not re.fullmatch("[a-f0-9]{64}", digest) or not re.fullmatch(
        "[A-Za-z0-9_]{1,32}", quantization
    ):
        raise ModelError("invalid_digest_or_quantization")

    async with httpx.AsyncClient(
        base_url=provider.url,
        transport=provider.transport,
        trust_env=False,
        follow_redirects=False,
    ) as client:
        version = (await _metadata(client, "version"))["version"]
        if not isinstance(version, str) or not re.fullmatch(
            r"\d+\.\d+\.\d+(?:[-+][\w.-]+)?", version
        ):
            raise ModelError("invalid_version")
        checks["version"] = version
        try:
            checks["before"] = await _snapshot(
                client, name, digest, provider.context, initial=True, exclusive=exclusive
            )
            if cold_start and checks["before"]["residency"] != "cold":
                raise ModelError("unload_failed")
        except ModelError as exc:
            # Before warmup there is no task trace to retain the refusal code.
            if exclusive:
                lab_trace.run_failure(exc.code)
            raise
        info = await _metadata(client, "show", model=name, options={"num_ctx": provider.context})
        model = model_details(info, provider, quantization)
        checks["model"] = {**model, "digest": digest}
        lab_trace.emit("model_identity", **checks["model"])
        if not cold_start:
            # Other suites retain their original report schema.
            del checks["model"]["advertised_context"]
        checks["gpu_before"] = _gpu(await read_gpu())
        _reconcile(checks["before"], checks["gpu_before"])
        lab_trace.emit(
            "environment_validated",
            version=version,
            gpu=checks["gpu_before"],
            before=checks["before"],
        )

        async def verify() -> Row:
            placement = await _snapshot(
                client, name, digest, provider.context, exclusive=exclusive, require_tag=cold_start
            )
            gpu = _gpu(await read_gpu())
            _reconcile(placement, gpu, checks["gpu_before"])
            return {"after": placement, "gpu": gpu}

        yield verify


async def diagnose(
    provider: OllamaProvider,
    digest: str,
    *,
    live: bool,
    quantization: str = "Q4_K_M",
    sample: Callable[[], Awaitable[str]] | None = None,
    tool_diagnostics: bool = False,
) -> Row:
    """Injected runs need both fakes. A real run requires an explicit opt-in and both devices."""
    injected = provider.transport is not None or sample is not None
    checks: Row = {}
    report: Row = {
        "scope": "injected" if injected else "live",
        "platform": sys.platform,
        "utc": datetime.now(UTC).isoformat(),
        "ok": False,
        "checks": checks,
    }
    trace: Row | None = {} if tool_diagnostics else None
    if trace is not None:
        report["tool_diagnostics"] = trace
    try:
        async with (
            monitor(
                provider, digest, checks, live=live, quantization=quantization, sample=sample
            ) as verify,
            aclosing(
                exercise(provider, tool_diagnostics=trace, residency=checks["before"]["residency"])
            ) as probes,
        ):
            async for label, reading in probes:
                checks[label] = reading
                try:
                    reading.update(await verify())
                except ModelError as exc:
                    # Preserve the cause before closing the suspended probe.
                    if current := lab_trace.current_turn():
                        current.error = exc.code
                    raise
                lab_trace.resources(reading, "after")
        report["ok"] = True
    except ModelError as exc:
        report["error"] = exc.code
    except (httpx.HTTPError, TimeoutError):
        report["error"] = "ollama_unreachable"
    except (ValueError, TypeError, KeyError, RecursionError):
        report["error"] = "invalid_metadata_or_fixture"
    if "error" in report:
        lab_trace.run_failure(report["error"])
    return report


async def investigation() -> Row:
    report: Row = {"scope": "synthetic_investigation", "platform": sys.platform, "ok": False}
    if sys.platform not in ("linux", "darwin"):
        return {**report, "error": "unsupported_sandbox"}
    from .autonomous import demonstrate

    result = await demonstrate(263, "verified_first")
    cost = result["cost"]
    if not (
        result["verified"]
        and result["evaluation"]["passed"]
        and result["stop"] == "review"
        and result["review"] == "pending"
        and result["evaluation"]["candidate"] == "verified_first"
        and cost["worker_calls"] == 3
        and cost["model_rounds"] == cost["external_writes"] == 0
        and cost["restarts"] == 1
    ):
        return {**report, "error": "unverified_investigation"}
    return {**report, "ok": True, "stop": "review", "cost": cost}


def main(argv: Sequence[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--live", action="store_true")
    mode.add_argument("--investigation", action="store_true")
    parser.add_argument("--digest", metavar="APPROVED_SHA256")
    parser.add_argument("--quantization")
    parser.add_argument(
        "--tool-diagnostics",
        action="store_true",
        help="Report redacted tool outcomes for the synthetic Deep scenario",
    )
    args = parser.parse_args(argv)
    if args.live and not args.digest:
        parser.error("--live requires an independently approved --digest")
    if args.investigation and (
        args.digest is not None or args.quantization is not None or args.tool_diagnostics
    ):
        parser.error("--investigation does not accept model or tool diagnostic options")
    try:
        if args.investigation:
            report = asyncio.run(investigation())
        else:
            report = asyncio.run(
                diagnose(
                    OllamaProvider.from_env(),
                    args.digest,
                    live=True,
                    tool_diagnostics=args.tool_diagnostics,
                    quantization=args.quantization if args.quantization is not None else "Q4_K_M",
                )
            )
    except Exception:  # noqa: BLE001 - keep fixture paths and server errors private.
        report = {
            "scope": "synthetic_investigation" if args.investigation else "live",
            "ok": False,
            "error": "sandbox_or_investigation_failed"
            if args.investigation
            else "configuration_or_runtime_error",
        }
    print(json.dumps(report, allow_nan=False))
    if report["ok"] is not True:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
