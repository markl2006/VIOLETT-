"""Exercise the standalone calibrated comparison with a synthetic Ollama inventory."""

import asyncio
import json
from dataclasses import replace
from unittest.mock import AsyncMock, Mock

import httpx
import pytest
from test_lab_agent import CONFIG
from test_lab_agent_registry import CANDIDATE, CANDIDATE_DIGEST, PairedFixture

from benchmarks.phase_1_adapter import eval_calibrated as cli
from benchmarks.phase_1_adapter import full

PAIR = replace(CONFIG, candidate_model=CANDIDATE, candidate_digest=CANDIDATE_DIGEST)


@pytest.fixture
def local(tmp_path, monkeypatch):
    driver = PairedFixture(CONFIG.model, CONFIG.digest)
    client = httpx.AsyncClient
    monkeypatch.setattr(
        httpx,
        "AsyncClient",
        lambda **kwargs: client(**{**kwargs, "transport": driver.provider.transport}),
    )
    monkeypatch.setattr("benchmarks.diagnostics._sample", driver.sample)
    monkeypatch.setattr("test_diagnostics.MODEL", CONFIG.model)
    monkeypatch.setattr("test_diagnostics.DIGEST", CONFIG.digest)
    monkeypatch.setattr(cli, "verify_checkout", Mock())
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    approval = tmp_path / "VIOLETT/LabAgent/approval.json"
    approval.parent.mkdir(parents=True)
    approval.write_text(json.dumps(PAIR.to_wire()))
    directory = tmp_path / "fixtures_heldout_calibrated"
    directory.mkdir()
    monkeypatch.setattr(cli.adapter, "fixture_path", lambda path: directory)
    for family in cli.FAMILIES:
        quota = 6 if family == "tools" else 12
        for n in range(1, 2 * quota + 1):
            key = f"calibrated-{family}-{n}"
            row = {"id": key, "family": family, "task": f"Task {key}", "expected": str(n)}
            (directory / f"{key}.json").write_text(json.dumps(row))
            driver.baseline_answers[row["task"]] = row["expected"] if n <= quota else "wrong"
            driver.answers[row["task"]] = row["expected"]
    return driver, approval, directory


def test_cli_uses_the_approved_pair_and_records_cold_evidence(local, tmp_path, capsys):
    driver, _, directory = local
    fingerprint = cli._fingerprint(directory)
    for family in cli.FAMILIES:
        (directory / f".cache-{family}.json").write_text('{"fixtures":[],"stats":{}}')
    output = tmp_path / "reports" / "result.json"
    cli.main(["--output", str(output)])
    assert "108 pairs" in capsys.readouterr().out
    report = json.loads(output.read_text())
    assert report["complete"] and report["commit"] == CONFIG.commit
    assert report["fixtures_sha256"] == fingerprint and len(fingerprint) == 64
    assert report["checks"]["model"]["digest"] == CONFIG.digest
    assert report["checks"]["candidate_model"]["digest"] == CANDIDATE_DIGEST
    assert report["checks"]["before"] == {"residency": "cold"}
    assert report["config"]["fixtures_dir"] == cli.adapter.HELDOUT_CALIBRATED_FIXTURES_DIR
    assert report["result"]["delta"] == 0.5 and report["result"]["passed"]
    assert len(report["traces"]) == 108 and "private" not in output.read_text()
    assert driver.resident is None
    assert [chat["model"] for chat in driver.chats] == (
        [CONFIG.model] * 108 + [CANDIDATE + ":latest"] * 108
    )
    assert all(chat["think"] and chat["options"]["num_ctx"] == 65536 for chat in driver.chats)
    assert cli.verify_checkout.call_count == 2
    assert "heldout_calibrated" not in full.SETS


@pytest.mark.parametrize("extra", [".cache-unknown.json", "calibrated-tools-13.json"])
def test_refuses_extra_json_before_inference(local, tmp_path, extra):
    driver, approval, directory = local
    (directory / extra).write_text("{}")
    with pytest.raises(ValueError, match="calibrate_heldout"):
        asyncio.run(cli.evaluate(approval, tmp_path / "report.json"))
    assert not driver.operations


@pytest.mark.parametrize("fault", ["no_candidate", "bad_pin", "bad_template", "family_pin"])
def test_refuses_unapproved_or_mismatched_models_before_inference(local, tmp_path, fault):
    driver, approval, _ = local
    if fault == "no_candidate":
        approval.write_text(json.dumps(CONFIG.to_wire()))
    elif fault == "bad_pin":
        driver.tags[CANDIDATE + ":latest"] = "0" * 64
    elif fault == "bad_template":
        driver.fault = "candidate_template"
    else:
        pins = {family: {"tag": family, "digest": "0" * 64} for family in cli.FAMILIES}
        approval.write_text(json.dumps(PAIR.to_wire() | {"candidate_models_by_family": pins}))
    output = tmp_path / "report.json"
    code = "unapproved_candidate" if fault == "no_candidate" else "model_identity_mismatch"
    with pytest.raises((cli.Fault, cli.ModelError), match=code):
        asyncio.run(cli.evaluate(approval, output))
    assert not output.exists() and not driver.chats


def test_refuses_invalid_or_incomplete_calibration_and_unsafe_outputs(local, tmp_path):
    driver, approval, directory = local
    target = tmp_path / "report.json"
    fixture = directory / "calibrated-reasoning-1.json"
    original = fixture.read_bytes()
    target.write_text("other report")
    for path in (
        target,
        approval,
        fixture,
        directory / "new.json",
        tmp_path / "fixtures" / "new.json",
    ):
        with pytest.raises((FileExistsError, ValueError)):
            asyncio.run(cli.evaluate(approval, path))
    assert fixture.read_bytes() == original and target.read_text() == "other report"
    assert json.loads(approval.read_text()) == PAIR.to_wire()
    assert len(list(directory.glob("*.json"))) == 108
    target.unlink()
    fixture.write_text(json.dumps(json.loads(original) | {"family": "memory"}))
    with pytest.raises(ValueError, match="Invalid calibrated fixture"):
        asyncio.run(cli.evaluate(approval, target))
    fixture.unlink()
    with pytest.raises(ValueError, match="calibrate_heldout"):
        asyncio.run(cli.evaluate(approval, target))
    assert not driver.operations and not target.exists()


def test_detects_a_changed_local_calibration_before_writing(local, tmp_path, monkeypatch):
    _, approval, directory = local
    output = tmp_path / "result.json"

    def swap_fixture(*_):
        path = directory / "calibrated-tools-1.json"
        row = json.loads(path.read_bytes())
        path.write_text(json.dumps(row | {"task": "Changed after the first read"}))
        return {}

    monkeypatch.setattr(cli, "_compare", AsyncMock(side_effect=swap_fixture))
    with pytest.raises(ValueError, match="changed during evaluation"):
        asyncio.run(cli.evaluate(approval, output))
    assert not output.exists()
