"""Windows loopback admission regressions with the production ASGI app."""

import asyncio

from fastapi import HTTPException, Request
import httpx
import pytest

from violett.prime_app import create_app, limited_body
from violett.voice_actions import prepare_draft, resolve_draft


LOCAL_ORIGIN = "http://127.0.0.1:8765"
ORIGIN_HEADER = {"Origin": LOCAL_ORIGIN}


def test_interrupted_upload_maps_to_client_error():
    async def disconnected():
        return {"type": "http.disconnect"}

    request = Request({"type": "http", "method": "POST", "path": "/api/prime/transcribe"}, disconnected)
    with pytest.raises(HTTPException) as error:
        asyncio.run(limited_body(request, max_bytes=1024))
    assert error.value.status_code == 400


def test_session_revoked_during_upload_cannot_commit_draft(tmp_path, monkeypatch):
    import main

    vault = tmp_path / "vault"
    vault.mkdir()
    monkeypatch.setenv("IRIS_VAULT_PATH", str(vault))
    monkeypatch.setattr(main, "ACTIONS_LOG_FILE", str(tmp_path / "draft-audit.jsonl"))
    action = prepare_draft("Admission check", "Temporary approval test.")

    class DraftSession:
        async def resolve_action(self, action_id, approved):
            assert action_id == action.id
            message, success = resolve_draft(action, approved)
            assert success
            return message

    app = create_app(port=8765, state_dir=tmp_path / "prime-state")
    runtime = app.state.prime
    runtime.history.initialize()
    conversation_id = runtime.history.create()["id"]
    runtime.sessions[conversation_id] = DraftSession()
    approval_path = f"/api/prime/conversations/{conversation_id}/actions/{action.id}"

    async def exercise():
        transport = httpx.ASGITransport(app=app, client=("127.0.0.1", 50200))
        async with (httpx.AsyncClient(transport=transport, base_url=LOCAL_ORIGIN) as owner,
                    httpx.AsyncClient(transport=transport, base_url=LOCAL_ORIGIN) as stale):
            for client, name in ((owner, "Local owner"), (stale, "Stale device")):
                signed_in = await client.post("/api/prime/local-session", headers=ORIGIN_HEADER, json={"name": name})
                assert signed_in.status_code == 200
                if client is stale:
                    stale_id = signed_in.json()["device"]["id"]

            upload_started = asyncio.Event()
            finish_upload = asyncio.Event()

            async def delayed_approval():
                upload_started.set()
                await asyncio.wait_for(finish_upload.wait(), timeout=3)
                yield b'{"approved":true}'

            request = asyncio.create_task(stale.post(
                approval_path,
                headers={**ORIGIN_HEADER, "Content-Type": "application/json"},
                content=delayed_approval(),
            ))
            try:
                await asyncio.wait_for(upload_started.wait(), timeout=3)
                revoked = await owner.delete(f"/api/prime/devices/{stale_id}", headers=ORIGIN_HEADER)
                assert revoked.status_code == 204
                assert not action.path.exists()
            finally:
                finish_upload.set()
                result = await asyncio.wait_for(request, timeout=3)
            assert result.status_code == 401
            assert not action.path.exists()

            approved = await owner.post(approval_path, headers=ORIGIN_HEADER, json={"approved": True})
            assert approved.status_code == 200
            assert action.path.read_text(encoding="utf-8") == action.content

    asyncio.run(exercise())
