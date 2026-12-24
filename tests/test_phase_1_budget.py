"""Offline benchmark budget and model-error evidence tests."""

import asyncio
from unittest.mock import AsyncMock

import pytest

from benchmarks import lab_trace
from benchmarks.phase_1_adapter import evaluate as adapter
from benchmarks.phase_1_adapter import full
from violett.prime.gate import load_fixtures
from violett.prime.ollama import OllamaProvider
from violett.prime.routing import ModelError
from violett.prime.types import Budget, Finish


def test_benchmark_budget():
    assert adapter.CONTEXT == adapter.benchmark_provider("qwen3.5:9b").context == 65536
    assert adapter._BUDGET == Budget(context_tokens=16384, output_tokens=49152, seconds=1800)


def test_calibrated_directory_is_separate_from_run_all():
    path = "benchmarks/phase_1_adapter/fixtures_heldout_calibrated"
    assert adapter.HELDOUT_CALIBRATED_FIXTURES_DIR == path
    assert adapter.fixture_path(path).name == "fixtures_heldout_calibrated"
    assert all(directory != path for directory, _ in full.SETS.values())


def test_model_error_scores_zero_and_next_fixture_is_still_measured(monkeypatch):
    fixtures = load_fixtures(adapter.DEFAULT_FIXTURES_DIR)
    answers = {f.task: f.expected for f in fixtures}
    events = []

    async def stream(self, prompt, budget):
        if self.model == "candidate" and prompt.text == fixtures[0].task:
            yield answers[prompt.text]
            raise ModelError("provider_timeout")
        yield answers[prompt.text]
        yield Finish("stop")

    monkeypatch.setattr(OllamaProvider, "stream", stream)
    monkeypatch.setattr(adapter, "unload", AsyncMock())
    with lab_trace.capture(lambda kind, data: events.append((kind, data))):
        report = asyncio.run(
            adapter.evaluate({"baseline_model": "base", "candidate_model": "candidate"})
        )
    assert len(report["traces"]) == len(fixtures)
    assert report["result"]["score_baseline"] == 1
    assert report["result"]["score_candidate"] == 0.9
    first, second = report["traces"][:2]
    assert (
        first["candidate_score"] == 0 and first["candidate_error"] == "model_error:provider_timeout"
    )
    assert first["candidate_latency_ms"] >= 0 and "baseline_error" not in first
    assert second["candidate_score"] == 1 and "candidate_error" not in second
    failed = [e for k, e in events if k == "task_completed" and e["status"] == "failed"]
    assert len(failed) == 1 and failed[0]["error"] == first["candidate_error"]
    assert failed[0]["task"] == first["id"] and failed[0]["arm"] == "candidate"


def test_non_model_errors_still_abort(monkeypatch):
    monkeypatch.setattr(
        adapter, "_answer", AsyncMock(side_effect=RuntimeError("implementation error"))
    )
    with pytest.raises(RuntimeError, match="implementation error"):
        asyncio.run(
            adapter._call(object(), load_fixtures(adapter.DEFAULT_FIXTURES_DIR)[0], "baseline", 1)
        )
