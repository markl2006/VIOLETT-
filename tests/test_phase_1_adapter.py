import asyncio
import json
from collections import Counter
from contextlib import asynccontextmanager
from dataclasses import replace
from hashlib import sha256
from pathlib import Path
from unittest.mock import AsyncMock

import pytest

from benchmarks import lab_trace
from benchmarks.phase_1_adapter.evaluate import (
    DEFAULT_FIXTURES_DIR,
    HELDOUT_EXT_FIXTURES_DIR,
    HELDOUT_FIXTURES_DIR,
    TRAIN_FIXTURES_DIR,
    TRAIN_V2_FIXTURES_DIR,
    TRAIN_V3_FIXTURES_DIR,
    TRAIN_V4_FIXTURES_DIR,
    TRAIN_V5_FIXTURES_DIR,
    TRAIN_V6_FIXTURES_DIR,
    evaluate,
)
from violett.prime.gate import gate, load_fixtures, score
from violett.prime.ollama import OllamaProvider
from violett.prime.routing import ModelError
from violett.prime.types import Finish, Message

FIXTURES_PER_FAMILY = {
    DEFAULT_FIXTURES_DIR: 2,
    HELDOUT_FIXTURES_DIR: 2,
    HELDOUT_EXT_FIXTURES_DIR: 6,
    TRAIN_FIXTURES_DIR: 2,
    TRAIN_V2_FIXTURES_DIR: 6,
    TRAIN_V3_FIXTURES_DIR: 8,
    TRAIN_V4_FIXTURES_DIR: 8,
    TRAIN_V5_FIXTURES_DIR: 12,
    TRAIN_V6_FIXTURES_DIR: 10,
}
STRUCTURED_PLANNING_ANSWERS = {
    "train-v6-planning-2": "(1) sign\n(2) insert\n(3) seal",
    "train-v6-planning-4": "skip F",
    "train-v6-planning-5": "3 up 1 down",
}
BASELINE = "qwen3.5:9b"
CANDIDATE = "violett-adapter-1:latest"


@pytest.fixture
def unload(monkeypatch):
    release = AsyncMock()
    monkeypatch.setattr("benchmarks.phase_1_adapter.evaluate.unload", release)
    return release


@pytest.mark.parametrize(("directory", "per_family"), FIXTURES_PER_FAMILY.items())
def test_fixture_schema(directory, per_family):
    files = sorted(Path(directory).glob("*.json"))
    fixtures = load_fixtures(directory)
    families = ("reasoning", "memory", "planning", "tools", "robustness")
    count = len(families) * per_family
    assert len(files) == len(fixtures) == len({f.id for f in fixtures}) == count
    assert len({f.task for f in fixtures}) == count
    assert Counter(f.family for f in fixtures) == dict.fromkeys(families, per_family)
    if directory == TRAIN_V6_FIXTURES_DIR:
        assert len({f.expected for f in fixtures}) == count
        assert {f.id for f in fixtures} == {
            f"train-v6-{family}-{i}" for family in families for i in range(1, per_family + 1)
        }
    for path, fixture in zip(files, fixtures, strict=True):
        raw = json.loads(path.read_text(encoding="utf-8"))
        assert raw.keys() == {"id", "family", "task", "expected"}
        assert all(isinstance(v, str) and v and v == v.strip() for v in raw.values())
        assert fixture.id == path.stem
        assert len(fixture.expected) <= 32
        if fixture.id in STRUCTURED_PLANNING_ANSWERS:
            assert fixture.expected == STRUCTURED_PLANNING_ANSWERS[fixture.id]
        else:
            assert not any(c.isspace() for c in fixture.expected)


@pytest.mark.parametrize("directory", [d for d in FIXTURES_PER_FAMILY if d != DEFAULT_FIXTURES_DIR])
def test_exact_output_instruction(directory):
    instruction = (
        "Reply with ONLY the exact answer ... no explanation, no quotes, "
        "no punctuation unless part of answer."
    )
    for fixture in load_fixtures(directory):
        assert fixture.task.endswith(instruction), fixture.id
        answer = fixture.expected
        assert score(f" {answer}\n", answer) == 1.0
        for extra in (f'"{answer}"', f"{answer}.", f"The answer is {answer}"):
            assert score(extra, answer) == 0.0, fixture.id


def test_training_heldout_and_retention_are_disjoint():
    ids, questions = set(), set()
    for directory in FIXTURES_PER_FAMILY:
        for fixture in load_fixtures(directory):
            # Formatting or changing the answer instruction cannot create a new example.
            question = " ".join(fixture.task.casefold().rsplit("reply with only", 1)[0].split())
            assert fixture.id not in ids, fixture.id
            assert question not in questions, fixture.id
            ids.add(fixture.id)
            questions.add(question)


@pytest.mark.parametrize(
    "directory",
    [
        TRAIN_FIXTURES_DIR,
        TRAIN_V2_FIXTURES_DIR,
        TRAIN_V3_FIXTURES_DIR,
        TRAIN_V4_FIXTURES_DIR,
        TRAIN_V5_FIXTURES_DIR,
        TRAIN_V6_FIXTURES_DIR,
        HELDOUT_EXT_FIXTURES_DIR,
    ],
)
def test_selected_set_resolves_outside_repo(monkeypatch, tmp_path, unload, directory):
    fixtures = load_fixtures(directory)
    answers = {f.task: f.expected for f in fixtures}
    monkeypatch.chdir(tmp_path)

    async def stream(self, prompt, budget):
        yield answers[prompt.text]
        yield Finish("stop")

    monkeypatch.setattr(OllamaProvider, "stream", stream)
    config = {
        "baseline_model": "same",
        "candidate_model": "same",
        "fixtures_dir": directory,
    }
    report = asyncio.run(evaluate(config))
    assert report["config"] == config
    assert report["result"]["n_fixtures"] == len(fixtures)
    assert [trace["id"] for trace in report["traces"]] == [f.id for f in fixtures]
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
    fixtures = load_fixtures(HELDOUT_FIXTURES_DIR)
    heldout = {f.task: f.expected for f in fixtures}
    providers = []
    monkeypatch.chdir(tmp_path)

    async def stream(self, prompt, budget):
        assert self.deterministic and self.allow_thinking and prompt.think
        assert (self.context, budget.output_tokens) == (65536, 49152)
        assert prompt.messages == (Message("user", prompt.text),)
        if prompt.text in original:
            yield original[prompt.text]
        else:
            assert unload.await_count == int(self.model == CANDIDATE)
            providers.append(self)
            yield heldout[prompt.text] if self.model == CANDIDATE else "wrong"
        yield Finish("stop")

    monkeypatch.setattr(OllamaProvider, "stream", stream)
    config = {"baseline_model": BASELINE, "candidate_model": CANDIDATE}
    report = asyncio.run(evaluate({**config, "fixtures_dir": HELDOUT_FIXTURES_DIR}))
    unload.assert_awaited_once()
    assert [p.model for p in providers] == [BASELINE] * 10 + [CANDIDATE] * 10
    assert providers[0] is not providers[10]
    assert report["config"]["fixtures_dir"] == HELDOUT_FIXTURES_DIR
    result = report["result"]
    assert result["score_baseline"] == 0.0
    assert result["score_candidate"] == result["delta"] == 1.0
    assert result["passed"] is True
    for fixture, row, trace in zip(fixtures, result["per_fixture"], report["traces"], strict=True):
        assert fixture.id == row["id"] == trace["id"]
        assert row["baseline"] == trace["baseline_score"] == 0.0
        assert row["candidate"] == trace["candidate_score"] == 1.0

    retention = asyncio.run(evaluate(config))["result"]
    assert retention["score_baseline"] == retention["score_candidate"] == 1.0
    assert retention["delta"] == 0.0


@pytest.mark.parametrize("flag", [None, "0", "true", "1"])
def test_raw_debug_is_local_and_opt_in(monkeypatch, tmp_path, capsys, unload, flag):
    if flag is None:
        monkeypatch.delenv("VIOLETT_DEBUG_RAW", raising=False)
    else:
        monkeypatch.setenv("VIOLETT_DEBUG_RAW", flag)
    task = "Synthetic ordering task"
    fixture = {"id": "example", "family": "planning", "task": task, "expected": "DBAC"}
    (tmp_path / "example.json").write_text(json.dumps(fixture), encoding="utf-8")

    async def stream(self, prompt, budget):
        yield "wrong\nanswer" if self.model == BASELINE else " DBAC\n"
        yield Finish("stop")

    monkeypatch.setattr(OllamaProvider, "stream", stream)
    config = {
        "baseline_model": BASELINE,
        "candidate_model": CANDIDATE,
        "fixtures_dir": str(tmp_path),
    }
    events = []
    with lab_trace.capture(lambda kind, data: events.append((kind, data))):
        report = asyncio.run(evaluate(config))

    stdout, stderr = capsys.readouterr()
    assert stdout == ""
    assert task not in stderr
    for private in (task, "wrong", "DBAC", "task_sha256"):
        assert private not in json.dumps([events, report])
    if flag != "1":
        assert stderr == ""
        return
    first, miss, second, hit = stderr.splitlines()
    fingerprint = sha256(task.encode()).hexdigest()
    assert f"batch arm=baseline model={BASELINE}" in first
    assert f"batch arm=candidate model={CANDIDATE}" in second
    assert str(tmp_path.resolve()) in first and str(tmp_path.resolve()) in second
    assert f"arm=baseline model={BASELINE} fixture='example' task_sha256={fingerprint}" in miss
    assert f"arm=candidate model={CANDIDATE} fixture='example' task_sha256={fingerprint}" in hit
    assert r"output='wrong\nanswer' score=0.0" in miss
    assert r"output=' DBAC\n' score=1.0" in hit


@pytest.mark.parametrize(
    ("override", "error"),
    [({"model": BASELINE}, "invalid_model"), ({"deterministic": False}, "invalid_provider")],
)
def test_candidate_context_cannot_replace_model_or_decoding(monkeypatch, unload, override, error):
    @asynccontextmanager
    async def context(provider):
        if provider.model == CANDIDATE:
            provider = replace(provider, **override)
        yield provider, None

    async def stream(self, prompt, budget):
        assert self.model == BASELINE
        yield "wrong"
        yield Finish("stop")

    monkeypatch.setattr(OllamaProvider, "stream", stream)
    config = {"baseline_model": BASELINE, "candidate_model": CANDIDATE}
    with pytest.raises(ModelError, match=error):
        asyncio.run(evaluate(config, arm_context=context))
    unload.assert_awaited_once()


def test_refuses_a_gate_result_with_swapped_arms(monkeypatch, unload):
    answers = {f.task: f.expected for f in load_fixtures(DEFAULT_FIXTURES_DIR)}

    async def stream(self, prompt, budget):
        yield answers[prompt.text] if self.model == CANDIDATE else "wrong"
        yield Finish("stop")

    def swapped(fixtures, baseline_fn, candidate_fn):
        return gate(fixtures, candidate_fn, baseline_fn)

    monkeypatch.setattr(OllamaProvider, "stream", stream)
    monkeypatch.setattr("benchmarks.phase_1_adapter.evaluate.gate", swapped)
    with pytest.raises(ModelError, match="invalid_adapter_report"):
        asyncio.run(evaluate({"baseline_model": BASELINE, "candidate_model": CANDIDATE}))


def test_incomplete_stream_is_a_paired_miss(monkeypatch, unload):
    async def stream(self, prompt, budget):
        yield "unfinished"

    monkeypatch.setattr(OllamaProvider, "stream", stream)
    report = asyncio.run(evaluate({"baseline_model": "baseline", "candidate_model": "candidate"}))
    assert report["result"]["score_baseline"] == report["result"]["score_candidate"] == 0.0
    for trace in report["traces"]:
        assert (
            trace["baseline_error"] == trace["candidate_error"] == "model_error:incomplete_response"
        )
