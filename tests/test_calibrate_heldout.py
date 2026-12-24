"""Calibration selection runs against injected answers and temporary outputs only."""

import asyncio
import json
from collections import Counter
from unittest.mock import AsyncMock

import pytest

from benchmarks.phase_1_adapter import calibrate_heldout as calibration
from benchmarks.phase_1_adapter import generators
from benchmarks.phase_1_adapter.generate_train_v7 import TRAIN_V7_SEED
from violett.prime.gate import load_fixtures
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
    assert manifest["passed"] == manifest["failed"] == 60 and manifest["base_score"] == 0.5
    folder = tmp_path / calibration.NAME
    rows = load_fixtures(folder)
    assert len(rows) == len({f.task for f in rows}) == 120
    assert not {f.task for f in rows} & generators.existing_tasks()
    assert {f.id for f in rows} == {
        f"calibrated-{family}-{n}" for family in generators.FAMILIES for n in range(1, 25)
    }
    for family, stats in manifest["families"].items():
        assert stats["selected_passed"] == stats["selected_failed"] == 12
        assert stats["model_errors"] == 1
        assert stats["attempted"] == calls[family] == stats["passed"] + stats["failed"]
    assert json.loads((tmp_path / f"{calibration.NAME}_manifest.json").read_text()) == manifest
    seen.clear()
    calls.clear()
    with pytest.raises(FileExistsError, match="force"):
        asyncio.run(calibration.calibrate(root=tmp_path))
    assert not calls
    assert asyncio.run(calibration.calibrate(root=tmp_path, force=True)) == manifest
    assert load_fixtures(folder) == rows


def test_calibration_shortfall_leaves_existing_files_untouched(monkeypatch, tmp_path):
    directory = tmp_path / calibration.NAME
    directory.mkdir()
    original = directory / "previous.json"
    original.write_text("previous")
    answer = AsyncMock(side_effect=ModelError("provider_disconnected"))
    monkeypatch.setattr(calibration.adapter, "_answer", answer)
    with pytest.raises(RuntimeError, match="No fixtures written"):
        asyncio.run(calibration.calibrate(root=tmp_path, force=True))
    assert answer.await_count == calibration.MAX_PER_FAMILY
    assert original.read_text() == "previous"
    assert not (tmp_path / f"{calibration.NAME}_manifest.json").exists()
