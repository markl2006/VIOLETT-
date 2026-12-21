"""Run the paired adapter with locally approved, digest-pinned Ollama models."""

import asyncio
import sys
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import replace

import httpx

from benchmarks.diagnostics import _models, monitor
from benchmarks.local_models import _metadata
from benchmarks.phase_1_adapter import evaluate as adapter
from violett.prime.gate import load_fixtures
from violett.prime.ollama import OllamaProvider
from violett.prime.routing import ModelError

from .contracts import CONTEXT, Config, Row, Settings, canonical_tag, require, utc

FIXTURE_DIRS = {
    "baseline": adapter.DEFAULT_FIXTURES_DIR,
    "heldout": adapter.HELDOUT_FIXTURES_DIR,
    "train": adapter.TRAIN_FIXTURES_DIR,
}


def _config(
    model: str,
    fixtures_dir: str,
    *,
    candidate_model: str | None = None,
    candidate_digest: str | None = None,
    approved: Config | None = None,
) -> Row:
    require(fixtures_dir in FIXTURE_DIRS.values())
    if approved is not None:
        require(model == approved.model, "invalid_model")
        candidate_model, _ = approved.resolve_candidate(candidate_model, candidate_digest)
    else:
        require(
            candidate_model in (None, model) and candidate_digest is None, "unapproved_candidate"
        )
    return {
        "baseline_model": model,
        "candidate_model": candidate_model or model,
        "fixtures_dir": fixtures_dir,
    }


async def _unload(client: httpx.AsyncClient) -> None:
    """Drain the local inventory and wait for Ollama to release the GPU."""
    resident = _models(await _metadata(client, "ps"))
    if not resident:
        return
    for row in resident:
        reply = await _metadata(client, "generate", model=row["name"], keep_alive=0, stream=False)
        if reply.get("done") is not True:
            raise ModelError("unload_failed")
    for _ in range(50):
        if not _models(await _metadata(client, "ps")):
            return
        await asyncio.sleep(0.1)
    raise ModelError("unload_failed")


async def _compare(provider: OllamaProvider, config: Row, approved: Config, checks: Row) -> Row:
    """Verify both tags up front, then monitor each cold load and its matching inference."""
    require(
        provider.url == "http://127.0.0.1:11434"
        and provider.context == CONTEXT
        and not provider.token
        and not provider.allow_thinking
        and provider.transport is None,
        "invalid_provider",
    )
    candidate, digest = approved.resolve_candidate(config["candidate_model"])
    pins = {approved.model: approved.digest, canonical_tag(candidate): digest}
    async with httpx.AsyncClient(
        base_url=provider.url, trust_env=False, follow_redirects=False
    ) as client:
        tags = _models(await _metadata(client, "tags"))
        for tag, pin in pins.items():
            if [row["digest"] for row in tags if row["name"] == tag] != [pin]:
                raise ModelError("digest_mismatch")

        @asynccontextmanager
        async def arm_context(arm: OllamaProvider) -> AsyncIterator[OllamaProvider]:
            tag = canonical_tag(arm.model)
            active = replace(provider, model=tag)
            observation = {}
            async with monitor(
                active,
                pins[tag],
                observation,
                live=True,
                quantization="Q4_K_M",
                sample=None,
                exclusive=True,
            ) as verify:
                require(observation["before"]["residency"] == "cold", "unload_failed")
                if not checks:
                    checks.update(observation)
                require(
                    observation["version"] == checks["version"]
                    and all(
                        observation["gpu_before"][key] == checks["gpu_before"][key]
                        for key in ("name", "driver", "total_mib")
                    ),
                    "environment_changed",
                )
                key = "model" if tag == approved.model else "candidate_model"
                require(
                    checks.setdefault(key, observation["model"]) == observation["model"],
                    "invalid_model",
                )
                try:
                    yield active
                    await verify()
                finally:
                    # Also release the last candidate so a subsequent A/A run starts clean.
                    await _unload(client)

        await _unload(client)
        return await adapter.evaluate(config, arm_context=arm_context)


async def run(
    provider: OllamaProvider,
    digest: str,
    *,
    fixtures_dir: str = adapter.DEFAULT_FIXTURES_DIR,
    candidate_model: str | None = None,
    candidate_digest: str | None = None,
    approved: Config | None = None,
) -> Row:
    if approved is not None:
        require(digest == approved.digest, "invalid_digest")
    elif candidate_model == provider.model and candidate_digest == digest:
        candidate_digest = None
    config = _config(
        provider.model,
        fixtures_dir,
        candidate_model=candidate_model,
        candidate_digest=candidate_digest,
        approved=approved,
    )
    checks = {}
    started = utc()
    if config["candidate_model"] == provider.model:
        async with monitor(
            provider, digest, checks, live=True, quantization="Q4_K_M", sample=None, exclusive=True
        ) as verify:
            report = await adapter.evaluate(config, verify=verify)
    else:
        require(approved is not None, "unapproved_candidate")
        report = await _compare(provider, config, approved, checks)
    return {
        **report,
        "scope": "live",
        "platform": sys.platform,
        "utc": started,
        "checks": checks,
        "complete": True,
    }


def validate(
    report: Row, settings: Settings, trials: list[tuple], approved: Config, identities: list[Row]
) -> None:
    """A completed measurement is valid even when the improvement gate is false."""
    directory = FIXTURE_DIRS[settings.configuration]
    fixtures = load_fixtures(adapter.fixture_path(directory))
    config = _config(
        settings.model,
        directory,
        approved=approved,
        candidate_model=settings.candidate_model,
        candidate_digest=settings.candidate_digest,
    )
    result = report["result"]
    require(
        report["suite"] == settings.suite
        and report["complete"] is True
        and report["config"] == config
        and report["baseline_model"] == settings.model
        and report["candidate_model"] == config["candidate_model"]
        and type(result["passed"]) is bool
        and result["n_fixtures"]
        == len(fixtures)
        == len(report["traces"])
        == len(result["per_fixture"])
        and len(trials) == 2 * len(fixtures) > 0,
        "invalid_adapter_report",
    )
    if settings.candidate_model:
        candidate = report["checks"]["candidate_model"]
        require(
            candidate["tag"] == canonical_tag(settings.candidate_model)
            and candidate["digest"] == approved.candidate_digest
            and candidate["context"] == settings.context
            and candidate["thinking"] is False
            and candidate["quantization"] == "Q4_K_M"
            and identities == [report["checks"]["model"], candidate] * len(fixtures),
            "invalid_model",
        )
    else:
        require("candidate_model" not in report["checks"], "invalid_model")
    observed = iter(trials)
    for fixture, trace, scores in zip(
        fixtures, report["traces"], result["per_fixture"], strict=True
    ):
        require(
            trace["id"] == scores["id"] == fixture.id
            and trace["family"] == scores["family"] == fixture.family,
            "invalid_adapter_report",
        )
        for arm in ("baseline", "candidate"):
            side, task, repeat, status, error, elapsed = next(observed)
            correct = scores[arm] == 1.0
            require(
                (side, task, repeat) == (arm, fixture.id, 1)
                and scores[arm] in (0.0, 1.0)
                and trace[f"{arm}_score"] == scores[arm]
                and status == ("succeeded" if correct else "failed")
                and error == (None if correct else "incorrect_reasoning")
                and type(elapsed) is int
                and elapsed >= 0
                and trace[f"{arm}_latency_ms"] == elapsed / 1_000_000,
                "invalid_trace",
            )
