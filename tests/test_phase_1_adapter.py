import asyncio
from collections import Counter

import pytest

from benchmarks import lab_trace
from benchmarks.phase_1_adapter.evaluate import DEFAULT_FIXTURES_DIR, evaluate
from violett.prime.gate import load_fixtures
from violett.prime.ollama import OllamaProvider
from violett.prime.routing import ModelError
from violett.prime.types import Finish, Message


def test_same_model_aa(monkeypatch):
    fixtures = load_fixtures(DEFAULT_FIXTURES_DIR)
    assert Counter(f.family for f in fixtures) == {
        "reasoning": 2,
        "memory": 2,
        "planning": 2,
        "tools": 2,
        "robustness": 2,
    }
    calls = []
    events = []

    async def stream(self, prompt, budget):
        assert prompt.messages == (Message("user", prompt.text),)
        calls.append((self.model, prompt.text))
        yield "Ce"
        yield "dar\n"
        yield Finish("stop")

    monkeypatch.setattr(OllamaProvider, "stream", stream)
    config = {"baseline_model": "same", "candidate_model": "same"}
    with lab_trace.capture(lambda kind, data: events.append((kind, data))):
        report = asyncio.run(evaluate(config))

    assert calls == [("same", f.task) for f in fixtures for _ in range(2)]
    assert report["suite"] == "phase_1_adapter"
    assert report["config"] == {**config, "fixtures_dir": DEFAULT_FIXTURES_DIR}
    assert report["baseline_model"] == report["candidate_model"] == "same"
    result = report["result"]
    assert result["delta"] == 0.0
    assert result["passed"] is False
    assert result["p_value"] == 1.0
    assert result["score_baseline"] == result["score_candidate"] == 0.1
    assert result["n_fixtures"] == len(report["traces"]) == 10

    assert [kind for kind, _ in events] == ["task_started", "task_completed"] * 20
    progress = iter(events)
    for fixture, trace in zip(fixtures, report["traces"], strict=True):
        assert (trace["id"], trace["family"]) == (fixture.id, fixture.family)
        for arm in ("baseline", "candidate"):
            _, start = next(progress)
            _, end = next(progress)
            assert start["restricted"] is True
            for event in (start, end):
                assert (event["task"], event["arm"], event["total"]) == (fixture.id, arm, 20)
                assert not {"prompt", "response", "expected", "output"} & event.keys()
            assert trace[f"{arm}_score"] == float(fixture.expected == "Cedar")
            assert trace[f"{arm}_latency_ms"] == end["elapsed_ns"] / 1_000_000 >= 0


def test_distinct_models_are_scored_separately(monkeypatch):
    answers = {f.task: f.expected for f in load_fixtures(DEFAULT_FIXTURES_DIR)}

    async def stream(self, prompt, budget):
        yield answers[prompt.text] if self.model == "candidate" else "wrong"
        yield Finish("stop")

    monkeypatch.setattr(OllamaProvider, "stream", stream)
    report = asyncio.run(evaluate({"baseline_model": "baseline", "candidate_model": "candidate"}))
    assert report["result"]["delta"] == 1.0
    assert report["result"]["passed"] is True
    assert all(t["baseline_score"] == 0 and t["candidate_score"] == 1 for t in report["traces"])


def test_incomplete_stream_is_not_scored(monkeypatch):
    async def stream(self, prompt, budget):
        yield "unfinished"

    monkeypatch.setattr(OllamaProvider, "stream", stream)
    with pytest.raises(ModelError, match="incomplete_response"):
        asyncio.run(evaluate({"baseline_model": "baseline", "candidate_model": "candidate"}))
