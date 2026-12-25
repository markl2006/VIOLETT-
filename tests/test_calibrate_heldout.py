"""Calibration selection runs against injected answers and temporary outputs only."""

import asyncio
import json
from collections import Counter
from unittest.mock import AsyncMock

import pytest

from benchmarks.phase_1_adapter import calibrate_heldout as calibration
from benchmarks.phase_1_adapter import evaluate as adapter
from benchmarks.phase_1_adapter import generators
from benchmarks.phase_1_adapter.generate_train_v7 import TRAIN_V7_SEED
from violett.prime.routing import ModelError


def test_balanced_selection_extends_pools_counts_model_errors_and_replays(monkeypatch, tmp_path):
    real_generate = generators.generate
    expected = {}
    sizes = []
    seen = set()
    calls = Counter()

    def generate(family, count, seed, *args, **kwargs):
        rows = real_generate(family, count, seed, *args, **kwargs)
        sizes.append(count)
        if count == 120:
            assert Counter(r["difficulty"] for r in rows) == dict.fromkeys(
                generators.DIFFICULTIES, 40
            )
        else:
            assert all(row["difficulty"] == "hard" for row in rows)
        for r in rows:
            expected[r["task"]] = (family, r["expected"])
        return rows

    async def answer(provider, task):
        assert provider.model == "qwen3.5:9b"
        assert provider.deterministic and provider.allow_thinking and provider.context == 65536
        assert task not in seen
        seen.add(task)
        family, value = expected[task]
        calls[family] += 1
        if calls[family] == 1:
            raise ModelError("provider_timeout")
        if family == "memory" and calls[family] <= 120:
            return value
        return value if calls[family] % 2 == 0 else "wrong"

    monkeypatch.setattr(generators, "generate", generate)
    monkeypatch.setattr(calibration.adapter, "_answer", answer)
    manifest = asyncio.run(calibration.calibrate(root=tmp_path))
    assert sizes == [120, 20, 20, 120, 120, 120, 120]
    assert calls["memory"] > 120
    assert manifest["seed"] == calibration.CALIBRATION_SEED != TRAIN_V7_SEED
    assert manifest["generator_sha256"] == generators.generator_sha256()
    assert manifest["n_fixtures"] == 108
    assert manifest["passed"] == manifest["failed"] == 54 and manifest["base_score"] == 0.5
    folder = tmp_path / calibration.NAME
    rows = adapter.load_fixtures(folder)
    assert len(rows) == len({f.task for f in rows}) == 108
    assert not {f.task for f in rows} & generators.existing_tasks(exclude_dir=calibration.NAME)
    assert {f.id for f in rows} == {
        f"calibrated-{family}-{n}"
        for family in generators.FAMILIES
        for n in range(1, 13 if family == "tools" else 25)
    }
    for family, stats in manifest["families"].items():
        quota = 6 if family == "tools" else 12
        assert stats["quota"] == stats["selected_passed"] == stats["selected_failed"] == quota
        assert stats["selected"] == quota * 2
        assert stats["model_errors"] == 1
        assert stats["selected_model_errors"] == 0
        assert stats["attempted"] == calls[family] == stats["passed"] + stats["failed"]
        cache = json.loads((folder / f".cache-{family}.json").read_bytes())
        assert cache["stats"] == stats
        assert len(cache["fixtures"]) == quota * 2
        for row in cache["fixtures"]:
            assert json.loads((folder / f"{row['id']}.json").read_bytes()) == row
    assert json.loads((tmp_path / f"{calibration.NAME}_manifest.json").read_text()) == manifest
    seen.clear()
    calls.clear()
    assert asyncio.run(calibration.calibrate(root=tmp_path)) == manifest
    assert not calls
    (folder / ".cache-memory.json").write_text("corrupt")
    assert asyncio.run(calibration.calibrate(root=tmp_path, force=True)) == manifest
    assert set(calls) == set(generators.FAMILIES)
    assert adapter.load_fixtures(folder) == rows


def test_tools_shortfall_and_resume_with_exactly_six_misses(monkeypatch, tmp_path, capsys):
    monkeypatch.setattr(generators, "ROOT", tmp_path)
    calls = Counter()
    tools_misses = 5

    def generate(family, count, seed, **_):
        return [{"task": f"{family} {seed} {i}", "expected": "yes"} for i in range(count)]

    async def answer(provider, task):
        family = task.split()[0]
        calls[family] += 1
        if family == "tools":
            if calls[family] <= 2:
                raise ModelError("provider_timeout")
            return "no" if calls[family] <= tools_misses else "yes"
        return "yes" if calls[family] % 2 else "no"

    monkeypatch.setattr(generators, "generate", generate)
    monkeypatch.setattr(adapter, "_answer", answer)
    with pytest.raises(RuntimeError, match="need 6 passes and 6 failures, got 195 passes and 5"):
        asyncio.run(calibration.calibrate(root=tmp_path))
    folder = tmp_path / calibration.NAME
    path = tmp_path / f"{calibration.NAME}_manifest.json"
    completed = set(generators.FAMILIES) - {"tools"}
    assert {p.name for p in folder.iterdir()} == {f".cache-{f}.json" for f in completed}
    assert not path.exists()
    cached_tasks = generators.existing_tasks()
    assert len(cached_tasks) == 96
    assert not generators.existing_tasks(exclude_dir=calibration.NAME)
    calls.clear()
    tools_misses = 6
    select = AsyncMock(wraps=calibration._select)
    monkeypatch.setattr(calibration, "_select", select)
    manifest = asyncio.run(calibration.calibrate(root=tmp_path))
    assert select.await_count == 1 and select.await_args.args[1] == "tools"
    assert calls == {"tools": 120}
    assert manifest == json.loads(path.read_bytes())
    assert manifest["n_fixtures"] == 108
    assert manifest["passed"] == manifest["failed"] == 54 and manifest["base_score"] == 0.5
    assert manifest["families"]["tools"]["selected_model_errors"] == 2
    assert cached_tasks < {row.task for row in adapter.load_fixtures(folder)}
    printed = capsys.readouterr().out
    assert "memory (cached)" in printed and "Selected 6 of each" in printed


@pytest.mark.parametrize("fault", ["schema", "duplicate", "family", "id", "stats", "profile"])
def test_invalid_checkpoint_stops_before_probing(monkeypatch, tmp_path, fault):
    monkeypatch.setattr(generators, "ROOT", tmp_path)
    monkeypatch.setattr(generators, "FAMILIES", ("memory", "planning", "tools"))

    def generate(family, count, seed, **_):
        if family == "tools":
            raise RuntimeError("interrupted")
        return [{"task": f"{family}-{i}", "expected": str(i % 2)} for i in range(count)]

    monkeypatch.setattr(generators, "generate", generate)
    monkeypatch.setattr(adapter, "_answer", AsyncMock(return_value="0"))
    with pytest.raises(RuntimeError, match="interrupted"):
        asyncio.run(calibration.calibrate(root=tmp_path))
    folder = tmp_path / calibration.NAME
    path = folder / ".cache-planning.json"
    cache = json.loads(path.read_bytes())
    first = cache["fixtures"][0]
    if fault == "schema":
        del first["expected"]
    elif fault == "duplicate":
        first["task"] = json.loads((folder / ".cache-memory.json").read_bytes())["fixtures"][0][
            "task"
        ]
    elif fault == "family":
        first["family"] = "memory"
    elif fault == "id":
        first["id"] = "../outside"
    elif fault == "stats":
        cache["stats"]["selected_passed"] += 1
    else:
        cache["profile"]["seed"] += 1
    path.write_text(json.dumps(cache))
    select = AsyncMock()
    monkeypatch.setattr(calibration, "_select", select)
    with pytest.raises(ValueError, match="cache-planning"):
        asyncio.run(calibration.calibrate(root=tmp_path))
    select.assert_not_awaited()


def test_resume_forced_replacement_keeps_previous_publication_until_complete(monkeypatch, tmp_path):
    monkeypatch.setattr(generators, "ROOT", tmp_path)
    attempt = "original"
    interrupted = False

    def generate(family, count, seed, **_):
        if interrupted and family == "tools":
            raise RuntimeError("interrupted")
        return [{"task": f"{attempt}-{family}-{i}", "expected": str(i % 2)} for i in range(count)]

    monkeypatch.setattr(generators, "generate", generate)
    monkeypatch.setattr(adapter, "_answer", AsyncMock(return_value="0"))
    asyncio.run(calibration.calibrate(root=tmp_path))
    folder = tmp_path / calibration.NAME
    original = adapter.load_fixtures(folder)
    path = tmp_path / f"{calibration.NAME}_manifest.json"
    manifest = path.read_bytes()
    attempt, interrupted = "replacement", True
    with pytest.raises(RuntimeError, match="interrupted"):
        asyncio.run(calibration.calibrate(root=tmp_path, force=True))
    assert adapter.load_fixtures(folder) == original and path.read_bytes() == manifest
    assert not (folder / ".cache-tools.json").exists()
    interrupted = False
    select = AsyncMock(wraps=calibration._select)
    monkeypatch.setattr(calibration, "_select", select)
    path.write_bytes(manifest + b"\n")
    with pytest.raises(ValueError, match="different publication"):
        asyncio.run(calibration.calibrate(root=tmp_path))
    select.assert_not_awaited()
    path.write_bytes(manifest)
    updated = asyncio.run(calibration.calibrate(root=tmp_path))
    assert select.await_count == 1 and select.await_args.args[1] == "tools"
    assert all(row.task.startswith("replacement-") for row in adapter.load_fixtures(folder))
    assert asyncio.run(calibration.calibrate(root=tmp_path)) == updated
    assert select.await_count == 1


def test_calibration_shortfall_leaves_existing_files_untouched(monkeypatch, tmp_path):
    directory = tmp_path / calibration.NAME
    directory.mkdir()
    original = directory / "previous.json"
    original.write_text("previous")
    answer = AsyncMock(side_effect=ModelError("provider_disconnected"))
    monkeypatch.setattr(calibration.adapter, "_answer", answer)
    with pytest.raises(FileExistsError, match="force"):
        asyncio.run(calibration.calibrate(root=tmp_path))
    answer.assert_not_awaited()
    with pytest.raises(RuntimeError, match="No fixtures written"):
        asyncio.run(calibration.calibrate(root=tmp_path, force=True))
    assert answer.await_count == calibration.MAX_PER_FAMILY
    assert original.read_text() == "previous"
    assert not (tmp_path / f"{calibration.NAME}_manifest.json").exists()
