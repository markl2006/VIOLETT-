import asyncio
import os
import subprocess
from threading import Event

from fastapi import FastAPI
import httpx
import pytest

from violett.genesis import api, baseline
from violett.genesis.inference import InferenceScheduler, NotAdmitted
from violett.genesis.isolation import worker_factory
from violett.genesis.retrieval import recipe


def test_research_snapshot_has_only_the_reviewed_interpreter_and_full_lineage(tmp_path):
    receipt = baseline.research_baseline(tmp_path)
    assert receipt == baseline.research_baseline(tmp_path)
    assert set(receipt["files"]) == {"retrieval.py", "worker_entry.py"}
    sealed = tmp_path / "evaluators" / receipt["evaluator_archive_sha256"] / "suite.zip"
    with baseline.ZipFile(sealed) as archive:
        assert set(archive.namelist()) == {"evaluation.py","fixtures.py","retrieval.py"}
    parent = receipt["source_commit"]
    child = baseline.archive_variant(tmp_path, parent, recipe("graph"))
    def git(*args):
        return subprocess.check_output(["git","--git-dir",str(tmp_path/"sources.git"),*args], text=True).strip()
    assert git("rev-parse",child+"^") == parent
    assert set(git("ls-tree","--name-only",child).splitlines()) == set(receipt["files"]) | {"program.json"}


@pytest.mark.skipif(os.name != "nt", reason="The production recovery seal is Windows user-bound")
def test_encrypted_backup_opens_after_original_source_changes(tmp_path, monkeypatch):
    root, storage = tmp_path/"prime", tmp_path/"receipts"
    root.mkdir()
    (root/"app.py").write_text("version_one = True")
    monkeypatch.setattr(baseline,"PRIME_FILES",("app.py",))
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    receipt = baseline.capture_prime(storage, root)
    (root/"app.py").write_text("version_two = True")
    sealed = (storage/"prime-baselines"/receipt["source_sha256"]/"source.zip.dpapi").read_bytes()
    assert b"version_one" not in sealed
    with baseline.ZipFile(baseline.io.BytesIO(baseline._dpapi(sealed, decrypt=True))) as archive:
        assert archive.read("app.py") == b"version_one = True"


def test_restricted_worker_rejects_unknown_capabilities_source_drift_and_cancellation(tmp_path):
    cancelled = Event()
    factory = worker_factory(tmp_path/"workers", cancelled.is_set)
    with factory(recipe("baseline"), {}) as predict:
        assert predict("a fictional note") == []
        cancelled.set()
        with pytest.raises(TimeoutError):
            predict("another note")
    cancelled.clear()
    with pytest.raises(RuntimeError):
        with factory(dict(recipe("graph"), filesystem=True), {}):
            pytest.fail("Unreviewed capability admitted")
    with pytest.raises(ValueError):
        with worker_factory(tmp_path/"workers", expected_hashes={})(recipe("baseline"), {}):
            pytest.fail("Source drift admitted")
    assert list((tmp_path/"workers").iterdir()) == []


def test_foreground_bypasses_queued_research_and_failed_admission_releases_slot():
    async def exercise():
        broker = InferenceScheduler()
        order = []
        async def wait(role):
            try:
                async with broker.slot(role):
                    order.append(role)
            except NotAdmitted:
                order.append("deferred")
        async with broker.slot("genesis"):
            background = asyncio.create_task(wait("genesis"))
            primary = asyncio.create_task(wait("prime"))
            await asyncio.sleep(0)
            assert broker.snapshot(True)["queue"]["prime_waiting"] == 1
        await asyncio.gather(background, primary)
        assert order == ["deferred","prime"]
        assert broker.active is None and not broker.lock.locked()
    asyncio.run(exercise())


def test_local_pairing_and_control_are_bound_to_the_operator_and_origin(tmp_path):
    async def exercise():
        idle = {"idle":False, "active_requests":1, "foreground_sessions":0}
        service = api.GenesisService(tmp_path, idle=lambda:idle, gpu=lambda:{"temp_c":33})
        app = FastAPI()
        app.include_router(service.router)
        await service.start()
        try:
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://127.0.0.1") as client:
                url = "/api/genesis"
                assert (await client.get(url+"/idle")).json() == idle
                assert (await client.get(url+"/memory")).json() == {"items":[]}
                assert (await client.get(url,headers={"Host":"other.example"})).status_code == 403
                headers = {"X-Genesis-Client":"control-center"}
                assert (await client.get(url+"/session",headers=headers)).status_code == 401
                code = api.issue_pairing(tmp_path)
                assert (await client.post(url+"/session",headers=headers,json={"code":code})).status_code == 200
                assert (await client.post(url+"/session",headers=headers,json={"code":code})).status_code == 401
                token = (await client.get(url+"/session",headers=headers)).json()["token"]
                assert token != api.operator_token(tmp_path)
                auth = {"X-Genesis-Token":token}
                body = {"action":"start", "mode":"reference", "budget":{"generations":1}}
                assert (await client.post(url+"/control",json=body)).status_code == 403
                assert (await client.post(url+"/control",json=body,headers={**auth,"Origin":"https://elsewhere.example"})).status_code == 403
                assert (await client.post(url+"/control",json={**body,"path":"vault"},headers=auth)).status_code == 422
                assert (await client.post(url+"/control",json={**body,"budget":{"api_cents":1}},headers=auth)).status_code == 409
                assert (await client.post(url+"/control",json=body,headers=auth)).json()["mode"] == "reference"
                snapshot = (await client.get(url)).json()
                assert snapshot["gpu"]["temp_c"] == 33 and snapshot["workers"] == []
                assert (await client.post(url+"/control",json={"action":"emergency_stop"},headers=auth)).json()["mode"] == "emergency"
                await client.get(url+"/session", headers=headers)
                client.cookies.clear()
                assert (await client.post(url+"/control",json={"action":"rearm"},headers=auth)).status_code == 403
        finally:
            await service.close()
    asyncio.run(exercise())
