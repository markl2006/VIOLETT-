"""Run the paired adapter with locally approved, digest-pinned Ollama models."""

import sys
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import replace

import httpx

from benchmarks.diagnostics import _models, model_details, monitor
from benchmarks.local_models import _metadata
from benchmarks.phase_1_adapter import evaluate as adapter
from violett.prime.gate import load_fixtures
from violett.prime.ollama import OllamaProvider, ThinkingMode
from violett.prime.routing import ModelError

from .contracts import CONTEXT, Config, Row, Settings, canonical_tag, hex_id, require, utc

FIXTURE_DIRS = {
    "baseline": adapter.DEFAULT_FIXTURES_DIR,
    "heldout": adapter.HELDOUT_FIXTURES_DIR,
    "heldout_ext": adapter.HELDOUT_EXT_FIXTURES_DIR,
    "train": adapter.TRAIN_FIXTURES_DIR,
    "train_v2": adapter.TRAIN_V2_FIXTURES_DIR,
    "train_v4": adapter.TRAIN_V4_FIXTURES_DIR,
    "train_v5": adapter.TRAIN_V5_FIXTURES_DIR,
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


def _identity(model: Row) -> tuple:
    """Ollama's parameters text can change between loads of an identical model."""
    return tuple(
        model[field]
        for field in (
            "digest",
            "tag",
            "template_sha256",
            "quantization",
            "context",
            "advertised_context",
            "thinking",
            "thinking_capable",
            "thinking_default",
        )
    )


async def _compare(provider: OllamaProvider, config: Row, pins: dict[str, str], checks: Row) -> Row:
    """Probe each model cold once and verify placement and digest after every answer."""
    require(
        provider.url == "http://127.0.0.1:11434"
        and provider.context == CONTEXT
        and not provider.token
        and not provider.allow_thinking
        and provider.transport is None,
        "invalid_provider",
    )
    async with httpx.AsyncClient(
        base_url=provider.url, trust_env=False, follow_redirects=False
    ) as client:
        tags = _models(await _metadata(client, "tags"))
        for tag, pin in pins.items():
            if [row["digest"] for row in tags if row["name"] == tag] != [pin]:
                raise ModelError("digest_mismatch")

    @asynccontextmanager
    async def arm_context(
        arm: OllamaProvider,
    ) -> AsyncIterator[tuple[OllamaProvider, adapter.Verify]]:
        tag = canonical_tag(arm.model)
        active = replace(arm, model=tag)
        observation = {}
        async with monitor(
            active,
            pins[tag],
            observation,
            live=True,
            quantization="Q4_K_M",
            sample=None,
            exclusive=True,
            cold_start=True,
        ) as verify:
            if not checks:
                checks.update(observation)
            else:
                require(
                    observation["version"] == checks["version"]
                    and all(
                        observation["gpu_before"][key] == checks["gpu_before"][key]
                        for key in ("name", "driver", "total_mib")
                    ),
                    "environment_changed",
                )
                if tag == provider.model:
                    require(
                        _identity(checks["model"]) == _identity(observation["model"]),
                        "invalid_model",
                    )
                else:
                    checks["candidate_model"] = observation["model"]

            def verify_metadata(info: Row, mode: ThinkingMode) -> None:
                current = model_details(info, active, "Q4_K_M", mode=mode)
                current["digest"] = pins[tag]
                require(_identity(current) == _identity(observation["model"]), "invalid_model")

            yield replace(active, verify_metadata=verify_metadata), verify

    await adapter.unload()
    try:
        return await adapter.evaluate(config, arm_context=arm_context)
    finally:
        # Release the final batch even when a scored call or verification failed.
        await adapter.unload()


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
    pins = {provider.model: digest}
    if config["candidate_model"] != provider.model:
        require(approved is not None, "unapproved_candidate")
        name, pin = approved.resolve_candidate(config["candidate_model"], candidate_digest)
        pins[canonical_tag(name)] = pin
    report = await _compare(provider, config, pins, checks)
    return {
        **report,
        "scope": "live",
        "platform": sys.platform,
        "utc": started,
        "checks": checks,
        "complete": True,
    }


def validate(
    report: Row, settings: Settings, events: list[tuple[str, Row]], approved: Config
) -> None:
    """Bind each batch to one cold identity and each paired trace to both scored tasks."""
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
        and report.get("execution_order") == "batched"
        and report["config"] == config
        and report["baseline_model"] == settings.model
        and report["candidate_model"] == config["candidate_model"]
        and type(result["passed"]) is bool
        and result["n_fixtures"]
        == len(fixtures)
        == len(report["traces"])
        == len(result["per_fixture"])
        and len(fixtures) > 0,
        "invalid_adapter_report",
    )
    require(len(events) == 4 + 4 * len(fixtures), "invalid_trace")
    observed = iter(events)
    checks = report["checks"]
    require(("candidate_model" in checks) == bool(settings.candidate_model), "invalid_model")
    for arm in ("baseline", "candidate"):
        key = "candidate_model" if arm == "candidate" and settings.candidate_model else "model"
        model = checks[key]
        kind, identity = next(observed)
        require(
            kind == "model_identity"
            and model["tag"] == canonical_tag(config[f"{arm}_model"])
            and model["digest"]
            == (approved.digest if key == "model" else approved.candidate_digest)
            and model["context"] == settings.context
            and model["thinking"] is False
            and type(model["thinking_capable"]) is bool
            and (model["thinking_default"] is None or type(model["thinking_default"]) is bool)
            and model["quantization"] == "Q4_K_M"
            and type(model["advertised_context"]) is int
            and model["advertised_context"] >= settings.context
            and (model["template_sha256"] is None or hex_id(model["template_sha256"], 64))
            and _identity(identity) == _identity(model),
            "invalid_model",
        )
        kind, environment = next(observed)
        require(
            kind == "environment_validated" and environment["before"]["residency"] == "cold",
            "invalid_trace",
        )
        for fixture, trace, scores in zip(
            fixtures, report["traces"], result["per_fixture"], strict=True
        ):
            require(
                trace["id"] == scores["id"] == fixture.id
                and trace["family"] == scores["family"] == fixture.family,
                "invalid_adapter_report",
            )
            for expected in ("task_started", "task_completed"):
                kind, task = next(observed)
                require(
                    kind == expected
                    and task["scored"] is True
                    and task["family"] == fixture.family
                    and task["total"] == 2 * len(fixtures)
                    and (kind != "task_started" or task["restricted"] is True)
                    and (task["arm"], task["task"], task["repeat"]) == (arm, fixture.id, 1),
                    "invalid_trace",
                )
            correct = scores[arm] == 1.0
            elapsed = task["elapsed_ns"]
            require(
                scores[arm] in (0.0, 1.0)
                and trace[f"{arm}_score"] == scores[arm]
                and task["status"] == ("succeeded" if correct else "failed")
                and task["error"] == (None if correct else "incorrect_reasoning")
                and type(elapsed) is int
                and elapsed >= 0
                and trace[f"{arm}_latency_ms"] == elapsed / 1_000_000,
                "invalid_trace",
            )
