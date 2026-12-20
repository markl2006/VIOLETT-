"""Run the paired adapter with the workstation's single approved model."""

import sys
from pathlib import Path

from benchmarks.diagnostics import monitor
from benchmarks.phase_1_adapter import evaluate as adapter
from violett.prime.gate import load_fixtures
from violett.prime.ollama import OllamaProvider

from .contracts import Row, Settings, require, utc


def _config(model: str) -> Row:
    return {
        "baseline_model": model,
        "candidate_model": model,
        "fixtures_dir": adapter.DEFAULT_FIXTURES_DIR,
    }


async def run(provider: OllamaProvider, digest: str) -> Row:
    checks = {}
    started = utc()
    async with monitor(
        provider, digest, checks, live=True, quantization="Q4_K_M", sample=None, exclusive=True
    ) as verify:
        report = await adapter.evaluate(_config(provider.model), verify=verify)
    return {
        **report,
        "scope": "live",
        "platform": sys.platform,
        "utc": started,
        "checks": checks,
        "complete": True,
    }


def validate(report: Row, settings: Settings, trials: list[tuple]) -> None:
    """A completed A/A measurement is valid even when the improvement gate is false."""
    fixtures = load_fixtures(Path(adapter.__file__).with_name("fixtures"))
    result = report["result"]
    require(
        report["suite"] == settings.suite
        and report["complete"] is True
        and report["config"] == _config(settings.model)
        and report["baseline_model"] == report["candidate_model"] == settings.model
        and type(result["passed"]) is bool
        and result["n_fixtures"]
        == len(fixtures)
        == len(report["traces"])
        == len(result["per_fixture"])
        and len(trials) == 2 * len(fixtures) > 0,
        "invalid_adapter_report",
    )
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
