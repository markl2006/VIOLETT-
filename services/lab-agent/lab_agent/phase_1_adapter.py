"""Run the paired adapter with locally approved, digest-pinned Ollama models."""

import sys
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import replace

import httpx

from benchmarks.diagnostics import model_details, monitor
from benchmarks.phase_1_adapter import evaluate as adapter
from benchmarks.phase_1_adapter import full
from violett.prime.gate import load_fixtures, paired_sign_flip
from violett.prime.ollama import OllamaProvider, ThinkingMode

from .adapter_preflight import approved_pair, probe_pair, stop_models, verify_pins
from .contracts import (
    CONTEXT,
    Config,
    Row,
    Settings,
    canonical_tag,
    check_artifact,
    hex_id,
    require,
    utc,
)

FIXTURE_DIRS = {key: directory for key, (directory, _) in full.SETS.items()}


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


async def _compare(
    provider: OllamaProvider,
    config: Row,
    pins: dict[str, str],
    checks: Row,
    *,
    run_all: bool = False,
) -> Row:
    """Probe each model cold once and verify placement and digest after every answer."""
    require(
        provider.url == "http://127.0.0.1:11434"
        and provider.context == CONTEXT
        and not provider.token
        and not provider.allow_thinking
        and provider.transport is None,
        "invalid_provider",
    )
    identities = {}
    if run_all:
        identities = await probe_pair(pins, clear=True)
    else:
        async with httpx.AsyncClient(
            base_url=provider.url, trust_env=False, follow_redirects=False
        ) as client:
            await verify_pins(client, pins)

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
            if run_all:
                require(
                    _identity(observation["model"]) == _identity(identities[tag]),
                    "model_identity_mismatch",
                )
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

    if run_all:

        @asynccontextmanager
        async def stopped_arm(
            arm: OllamaProvider,
        ) -> AsyncIterator[tuple[OllamaProvider, adapter.Verify]]:
            tag = canonical_tag(arm.model)
            require(tag in pins, "model_identity_mismatch")
            try:
                async with arm_context(arm) as monitored:
                    yield monitored
            finally:
                await stop_models(tag)

        return await full.evaluate(config, arm_context=stopped_arm)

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


async def run_full(provider: OllamaProvider, approved: Config, settings: Settings) -> Row:
    pins = approved_pair(approved)
    require(
        provider.model == settings.model == approved.model
        and settings.candidate_model == approved.candidate_model
        and settings.candidate_digest == approved.candidate_digest,
        "model_identity_mismatch",
    )
    config = {"baseline_model": approved.model, "candidate_model": approved.candidate_model}
    checks = {}
    started = utc()
    report = await _compare(provider, config, pins, checks, run_all=True)
    # Monitor still reconciles the initial GPU with every placement during both arms.
    del checks["gpu_before"]
    for item in [report, *report["suites"].values()]:
        item.update(scope="live", platform=sys.platform, utc=started, checks=checks, complete=True)
    return report


def check_full_artifact(report: Row) -> None:
    """Permit only the eight standalone GateResults and numeric family totals.

    In particular the family name 'reasoning' is not a general exemption from
    the private-field filter. Each child passes the original redaction policy.
    """
    require(report["suites"].keys() == full.SETS.keys(), "invalid_adapter_report")
    require(report["family_summary"].keys() == full.FAMILIES, "invalid_adapter_report")
    check_artifact({k: v for k, v in report.items() if k not in ("suites", "family_summary")}, True)
    for child in report["suites"].values():
        check_artifact(child, True, gate_report=True)
    for metrics in report["family_summary"].values():
        require(
            metrics.keys() == {"baseline_rate", "candidate_rate", "wins", "losses", "ties"}
            and all(type(value) in (int, float) for value in metrics.values()),
            "restricted_artifact",
        )


def _validate_gate(result: Row) -> None:
    """Recheck each individual decision against the paired journal scores."""
    pairs = result["per_fixture"]
    base = [row["baseline"] for row in pairs]
    cand = [row["candidate"] for row in pairs]
    baseline = sum(base) / len(base)
    candidate = sum(cand) / len(cand)
    p = paired_sign_flip(base, cand)
    require(
        result
        == {
            "score_baseline": baseline,
            "score_candidate": candidate,
            "delta": candidate - baseline,
            "p_value": p,
            "passed": candidate > baseline and p < 0.05,
            "per_fixture": pairs,
            "n_fixtures": len(pairs),
        },
        "invalid_adapter_report",
    )


def validate(
    report: Row, settings: Settings, events: list[tuple[str, Row]], approved: Config
) -> None:
    """Bind each batch to one cold identity and each paired trace to both scored tasks."""
    run_all = settings.suite == full.SUITE
    common = {
        "suite",
        "scope",
        "platform",
        "utc",
        "complete",
        "checks",
        "baseline_model",
        "candidate_model",
    }
    if run_all:
        groups = full.load_sets()
        suites = report["suites"]
        checks = report["checks"]
        require(
            report.keys() == common | {"suites", "primary", "passed", "family_summary"}
            and suites.keys() == groups.keys()
            and report["suite"] == full.SUITE
            and report["complete"] is True
            and report["baseline_model"] == approved.model
            and report["candidate_model"] == approved.candidate_model == settings.candidate_model
            and type(report["passed"]) is bool
            and checks.keys() == {"model", "candidate_model", "version", "before"}
            and checks["before"] == {"residency": "cold"},
            "invalid_adapter_report",
        )
        template = checks["model"]["template_sha256"]
        require(
            hex_id(template, 64) and template == checks["candidate_model"]["template_sha256"],
            "model_identity_mismatch",
        )
    else:
        name = settings.configuration
        groups = {name: load_fixtures(adapter.fixture_path(FIXTURE_DIRS[name]))}
        suites = {name: report}

    fixtures, traces, per_fixture = [], [], []
    for name, group in groups.items():
        child = suites[name]
        config = _config(
            settings.model,
            FIXTURE_DIRS[name],
            approved=approved,
            candidate_model=settings.candidate_model,
            candidate_digest=settings.candidate_digest,
        )
        result = child["result"]
        require(
            child["suite"] == "phase_1_adapter"
            and child["complete"] is True
            and child.get("execution_order") == "batched"
            and child["config"] == config
            and child["baseline_model"] == settings.model
            and child["candidate_model"] == config["candidate_model"]
            and type(result["passed"]) is bool
            and result["n_fixtures"]
            == len(group)
            == len(child["traces"])
            == len(result["per_fixture"])
            and len(group) > 0,
            "invalid_adapter_report",
        )
        if run_all:
            require(
                child.keys() == common | {"config", "execution_order", "result", "traces"}
                and all(child[key] == report[key] for key in common - {"suite"}),
                "invalid_adapter_report",
            )
        fixtures.extend(group)
        traces.extend(child["traces"])
        per_fixture.extend(result["per_fixture"])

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
            and model["tag"] == canonical_tag(report[f"{arm}_model"])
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
        for fixture, trace, scores in zip(fixtures, traces, per_fixture, strict=True):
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

    if run_all:
        for child in suites.values():
            _validate_gate(child["result"])
        for key, value in full.summaries(suites).items():
            require(report[key] == value, "invalid_adapter_report")
