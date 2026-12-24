"""Check active sampling with a fake loopback transport. No model is needed."""

import asyncio
import json

import httpx
import pytest

from benchmarks.phase_1_adapter import generators, self_train
from benchmarks.phase_1_adapter.calibrate_heldout import CALIBRATION_SEED
from benchmarks.phase_1_adapter.generate_train_v7 import TRAIN_V7_SEED
from violett.prime.routing import ModelError


def test_mixed_tasks_first_and_only_verified_model_traces(monkeypatch):
    rows = [
        {"task": name, "family": "memory", "expected": "A", "thinking": "gold"}
        for name in ("easy", "miss", "mixed", "also easy", "timeout")
    ]
    samples = iter(["A", "A", "a", "A!", "B", " A\n", "A", "A", None, "A"])

    async def sample(client, model, task, seed):
        value = next(samples)
        if value is None:
            raise ModelError("provider_timeout")
        return value, f"sampled {task}"

    monkeypatch.setattr(self_train, "sample", sample)
    traces, stats = asyncio.run(self_train.select(None, "model", rows, k=2, limit=3, seed=1))
    assert [t["task"] for t in traces] == ["mixed", "timeout", "easy"]
    assert all(t["answer"] == "A" and t["thinking"] == f"sampled {t['task']}" for t in traces)
    assert stats == {
        "tasks": 5,
        "samples": 10,
        "correct_samples": 6,
        "model_errors": 1,
        "mixed_tasks": 2,
        "all_correct_tasks": 2,
        "no_correct_tasks": 1,
        "selected": 3,
        "selected_mixed": 2,
    }


def test_disjoint_rounds_reproducible_sampling_and_persistence(tmp_path, monkeypatch):
    answers = {}
    calls = []
    original = generators.generate

    def generate(*args):
        rows = original(*args)
        answers.update({r["task"]: r["expected"] for r in rows})
        return rows

    monkeypatch.setattr(generators, "generate", generate)

    def handle(request):
        assert request.url.path == "/api/chat"
        body = json.loads(request.content)
        assert body["think"] is True and body["stream"] is False
        options = body["options"]
        assert (options["num_ctx"], options["num_predict"]) == (65536, 49152)
        assert options["temperature"] == 0.7 and options["top_k"] > 1
        task = body["messages"][0]["content"]
        calls.append((task, options["seed"], body["model"]))
        answer = answers[task] if len(calls) % 2 else "wrong"
        return httpx.Response(
            200,
            json={
                "model": body["model"],
                "done": True,
                "done_reason": "stop",
                "message": {"content": answer, "thinking": "fake model trace"},
            },
        )

    async def run(directory):
        async with httpx.AsyncClient(
            base_url="http://127.0.0.1:11434", transport=httpx.MockTransport(handle)
        ) as client:
            return await self_train.collect(
                client,
                family="tools",
                seed=77,
                output_root=directory,
                tasks_per_family=3,
                round_models=["second:latest"],
            )

    first = asyncio.run(run(tmp_path / "one"))
    assert first[0]["model"] == "qwen3.5:9b" and first[1]["model"] == "second:latest"
    assert all(row["selected_mixed"] == row["selected"] == 3 for row in first)
    assert len({t for t, _, _ in calls}) == 12
    assert len({seed for _, seed, _ in calls}) == len(calls) == 24
    assert not {t for t, _, _ in calls} & generators.existing_tasks()
    assert first[0]["task_seed"] != first[1]["task_seed"]
    for i in (1, 2):
        directory = tmp_path / "one" / f"adapter-out-self-{i}-tools"
        cache = json.loads((directory / "thinking-traces.json").read_text())
        rows = json.loads((directory / "rows.json").read_text())
        assert len(rows) == len(cache["traces"]) == 3
        assert [t["id"] for t in cache["traces"]] == [r["id"] for r in rows]
        assert all(
            t["answer"] == t["expected"] and t["thinking"] == "fake model trace"
            for t in cache["traces"]
        )
        assert all(set(r) == {"id", "task", "family", "expected"} for r in rows)
        assert cache["task_seed"] not in (TRAIN_V7_SEED, CALIBRATION_SEED)
    first_calls = calls.copy()
    calls.clear()
    assert asyncio.run(run(tmp_path / "two")) == first
    assert first_calls == calls
    with pytest.raises(FileExistsError):
        asyncio.run(run(tmp_path / "one"))


@pytest.mark.parametrize(
    "change",
    [
        {"done_reason": "length"},
        {"model": "other"},
        {"message": {"content": "A"}},
        {"remote_host": "unexpected"},
        {"error": "invalid response"},
    ],
)
def test_no_incomplete_or_wrong_model_traces(change):
    def handle(request):
        return httpx.Response(
            200,
            json={
                "done": True,
                "done_reason": "stop",
                "model": "local",
                "message": {"content": "A", "thinking": "sample"},
                **change,
            },
        )

    async def run():
        async with httpx.AsyncClient(
            base_url="http://127.0.0.1", transport=httpx.MockTransport(handle)
        ) as client:
            await self_train.sample(client, "local", "task", 1)

    with pytest.raises(ModelError):
        asyncio.run(run())
