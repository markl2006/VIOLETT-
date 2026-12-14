import asyncio
from types import SimpleNamespace

import pytest

from memory import unified_memory
from violett.evolution_store import LabStore
from violett.learning import StudyUnavailable, remember_study, run_learning_job


def test_approved_study_excerpt_is_recalled_with_its_source(monkeypatch, tmp_path):
    monkeypatch.setattr(unified_memory, "DB_FILE", str(tmp_path / "memory.db"))
    monkeypatch.setattr(unified_memory, "FACTS_FILE", str(tmp_path / "facts.json"))
    vault = tmp_path / "notes"
    vault.mkdir()
    excerpt = "The calibration fixture uses a brass reference block."
    (vault / "Calibration.md").write_text(excerpt, encoding="utf-8")
    local = SimpleNamespace(_open_vault_note=lambda _: ("", {"vault": str(vault), "note": "Calibration.md"}))
    store = LabStore(tmp_path / "lab.sqlite3")
    store.initialize()
    job_id = store.enqueue_learning("vault", {"target": "Calibration"})
    job = store.take_learning()

    async def grounded(*args, **kwargs):
        return '{"selection":1,"takeaway":"Which reference block is used."}'

    status, result = asyncio.run(run_learning_job(job, local, (), 0, grounded))
    store.finish_learning(job, status, result)
    assert status == "review"
    assert unified_memory.recall_voice_facts("brass calibration") == []
    store.review_learning(job_id, True, remember_study)
    saved, = unified_memory.recall_voice_facts("brass calibration")
    assert saved["fact"] == excerpt
    assert saved["source"] == "voice_study: Calibration.md"

    async def invented(*args, **kwargs):
        return '{"selection":20,"takeaway":"Invented."}'

    with pytest.raises(StudyUnavailable, match="did not choose"):
        asyncio.run(run_learning_job(job, local, (), 0, invented))
