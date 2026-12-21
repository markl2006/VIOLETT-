import asyncio
import json
from collections import Counter
from pathlib import Path
from unittest.mock import AsyncMock

import pytest

from benchmarks import lab_trace
from benchmarks.phase_1_adapter.evaluate import (
    DEFAULT_FIXTURES_DIR,
    HELDOUT_FIXTURES_DIR,
    TRAIN_FIXTURES_DIR,
    evaluate,
)
from violett.prime.gate import load_fixtures, score
from violett.prime.ollama import OllamaProvider
from violett.prime.routing import ModelError
from violett.prime.types import Finish, Message

FIXTURE_SETS = (DEFAULT_FIXTURES_DIR, HELDOUT_FIXTURES_DIR, TRAIN_FIXTURES_DIR)


@pytest.fixture
def unload(monkeypatch):
    release = AsyncMock()
    monkeypatch.setattr("benchmarks.phase_1_adapter.evaluate.unload", release)
    return release


@pytest.mark.parametrize("directory", FIXTURE_SETS)
def test_fixture_schema(directory):
    files = sorted(Path(directory).glob("*.json"))
    fixtures = load_fixtures(directory)
    assert len(files) == len(fixtures) == len({f.id for f in fixtures}) == 10
    assert len({f.task for f in fixtures}) == 10
    assert Counter(f.family for f in fixtures) == {
        "reasoning": 2,
        "memory": 2,
        "planning": 2,
        "tools": 2,
        "robustness": 2,
    }
    for path, fixture in zip(files, fixtures, strict=True):
        raw = json.loads(path.read_text(encoding="utf-8"))
        assert raw.keys() == {"id", "family", "task", "expected"}
        assert all(isinstance(v, str) and v and v == v.strip() for v in raw.values())
        assert fixture.id == path.stem
        assert len(fixture.expected) <= 32 and not any(c.isspace() for c in fixture.expected)


@pytest.mark.parametrize("directory", [HELDOUT_FIXTURES_DIR, TRAIN_FIXTURES_DIR])
def test_exact_output_instruction(directory):
    instruction = (
        "Reply with ONLY the exact answer ... no explanation, no quotes, "
        "no punctuation unless part of answer."
    )
    fixtures = load_fixtures(directory)
    assert len(fixtures) == 10
    for fixture in fixtures:
        assert fixture.task.endswith(instruction), fixture.id
        answer = fixture.expected
        assert score(f" {answer}\n", answer) == 1.0
        for extra in (f'"{answer}"', f"{answer}.", f"The answer is {answer}"):
            assert score(extra, answer) == 0.0, fixture.id


def test_training_heldout_and_retention_are_disjoint():
    ids, questions = set(), set()
    for directory in FIXTURE_SETS:
        for fixture in load_fixtures(directory):
            # Formatting or changing the answer instruction cannot create a new example.
            question = " ".join(fixture.task.casefold().rsplit("reply with only", 1)[0].split())
            assert fixture.id not in ids, fixture.id
            assert question not in questions, fixture.id
            ids.add(fixture.id)
            questions.add(question)


def test_training_check_only_uses_training_examples(monkeypatch, tmp_path, unload):
    training = load_fixtures(TRAIN_FIXTURES_DIR)
    answers = {f.task: f.expected for f in training}
    monkeypatch.chdir(tmp_path)

    async def stream(self, prompt, budget):
        yield answers[prompt.text]
        yield Finish("stop")

    monkeypatch.setattr(OllamaProvider, "stream", stream)
    config = {
        "baseline_model": "same",
        "candidate_model": "same",
        "fixtures_dir": TRAIN_FIXTURES_DIR,
    }
    report = asyncio.run(evaluate(config))
    assert report["config"] == config
    assert [trace["id"] for trace in report["traces"]] == [f.id for f in training]
    assert report["result"]["score_baseline"] == report["result"]["score_candidate"] == 1.0


@pytest.mark.parametrize("selection", [{}, {"candidate_model": "same"}])
def test_same_model_aa(monkeypatch, selection, unload):
    fixtures = load_fixtures(DEFAULT_FIXTURES_DIR)
    calls = []
    events = []

    async def stream(self, prompt, budget):
        assert prompt.messages == (Message("user", prompt.text),)
        calls.append((self.model, prompt.text))
        yield "Ce"
        yield "dar\n"
        yield Finish("stop")

    monkeypatch.setattr(OllamaProvider, "stream", stream)
    config = {"baseline_model": "same", **selection}
    with lab_trace.capture(lambda kind, data: events.append((kind, data))):
        report = asyncio.run(evaluate(config))

    assert calls == [("same", f.task) for f in fixtures] * 2
    unload.assert_awaited_once()
    assert report["suite"] == "phase_1_adapter"
    assert report["config"] == {
        **config,
        "candidate_model": "same",
        "fixtures_dir": DEFAULT_FIXTURES_DIR,
    }
    assert report["baseline_model"] == report["candidate_model"] == "same"
    result = report["result"]
    assert result["delta"] == 0.0
    assert result["passed"] is False
    assert result["p_value"] == 1.0
    assert result["score_baseline"] == result["score_candidate"] == 0.1
    assert result["n_fixtures"] == len(report["traces"]) == 10

    assert [kind for kind, _ in events] == ["task_started", "task_completed"] * 20
    progress = iter(events)
    for arm in ("baseline", "candidate"):
        for fixture, trace in zip(fixtures, report["traces"], strict=True):
            assert (trace["id"], trace["family"]) == (fixture.id, fixture.family)
            _, start = next(progress)
            _, end = next(progress)
            assert start["restricted"] is True
            for event in (start, end):
                assert (event["task"], event["arm"], event["total"]) == (fixture.id, arm, 20)
                assert not {"prompt", "response", "expected", "output"} & event.keys()
            assert trace[f"{arm}_score"] == float(fixture.expected == "Cedar")
            assert trace[f"{arm}_latency_ms"] == end["elapsed_ns"] / 1_000_000 >= 0


def test_heldout_improvement_and_original_retention_are_scored_separately(
    monkeypatch, tmp_path, unload
):
    original = {f.task: f.expected for f in load_fixtures(DEFAULT_FIXTURES_DIR)}
    heldout = {f.task: f.expected for f in load_fixtures(HELDOUT_FIXTURES_DIR)}
    monkeypatch.chdir(tmp_path)

    async def stream(self, prompt, budget):
        if prompt.text in original:
            yield original[prompt.text]
        else:
            yield heldout[prompt.text] if self.model == "candidate" else "wrong"
        yield Finish("stop")

    monkeypatch.setattr(OllamaProvider, "stream", stream)
    config = {"baseline_model": "baseline", "candidate_model": "candidate"}
    report = asyncio.run(evaluate({**config, "fixtures_dir": HELDOUT_FIXTURES_DIR}))
    assert report["config"]["fixtures_dir"] == HELDOUT_FIXTURES_DIR
    assert report["result"]["delta"] == 1.0
    assert report["result"]["passed"] is True
    assert all(t["baseline_score"] == 0 and t["candidate_score"] == 1 for t in report["traces"])

    retention = asyncio.run(evaluate(config))["result"]
    assert retention["score_baseline"] == retention["score_candidate"] == 1.0
    assert retention["delta"] == 0.0


def test_incomplete_stream_is_not_scored(monkeypatch):
    async def stream(self, prompt, budget):
        yield "unfinished"

    monkeypatch.setattr(OllamaProvider, "stream", stream)
    with pytest.raises(ModelError, match="incomplete_response"):
        asyncio.run(evaluate({"baseline_model": "baseline", "candidate_model": "candidate"}))
