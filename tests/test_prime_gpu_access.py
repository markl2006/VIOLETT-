"""Exercise the protected GPU control routes without starting a model."""

import asyncio
from io import BytesIO
from uuid import uuid4
import wave

import httpx
import pytest
from fastapi.testclient import TestClient

from violett.prime_app import create_app


GPU = "/api/prime/gpu"
API = "/api/prime"
LOCAL = "http://127.0.0.1:8765"
PEER_HOST = "windows.example.ts.net"
PEER_ORIGIN = f"https://{PEER_HOST}"
PEER_LOGIN = "owner@example.invalid"
ORIGIN = {"Origin": LOCAL}


@pytest.fixture
def prime(tmp_path, monkeypatch):
    app = create_app(port=8765, state_dir=tmp_path, remote_origin=PEER_ORIGIN, remote_login=PEER_LOGIN)
    runtime = app.state.prime
    runtime.history.initialize()
    calls = []

    def fake_gpu_transition(paused):
        calls.append(paused)
        runtime.gpu_state = "paused" if paused else "active"

    monkeypatch.setattr(runtime, "set_gpu_paused", fake_gpu_transition)
    client = TestClient(app, base_url=LOCAL, client=("127.0.0.1", 50700))
    try:
        yield app, runtime, client, calls
    finally:
        client.close()


def local_sign_in(client):
    response = client.post(f"{API}/local-session", json={"name": "Windows owner"}, headers=ORIGIN)
    assert response.status_code == 200


def test_gpu_control_rejects_missing_session_origin_and_non_boolean(prime):
    _, _, client, calls = prime
    assert client.post(GPU, json={"paused": True}, headers=ORIGIN).status_code == 401
    local_sign_in(client)
    assert client.post(GPU, json={"paused": True}).status_code == 403
    assert client.post(GPU, json={"paused": True}, headers={"Origin": "https://wrong.invalid"}).status_code == 403
    for invalid in ({}, {"paused": "true"}, {"paused": 1}, {"paused": None}):
        assert client.post(GPU, json=invalid, headers=ORIGIN).status_code == 422
    assert client.post(GPU, content='{"paused":true}',
                       headers={**ORIGIN, "Content-Type": "text/plain"}).status_code == 415
    assert calls == []


def test_gpu_control_rejects_authenticated_non_loopback_origin(prime):
    app, _, client, calls = prime
    local_sign_in(client)
    code = client.post(f"{API}/pairing-code", headers=ORIGIN).json()["code"]
    headers = {
        "Origin": PEER_ORIGIN,
        "X-Forwarded-Host": PEER_HOST,
        "X-Forwarded-Proto": "https",
        "Tailscale-User-Login": PEER_LOGIN,
    }
    peer = TestClient(app, base_url=PEER_ORIGIN, headers=headers, client=("127.0.0.1", 50701))
    try:
        paired = peer.post(f"{API}/pair", json={"name": "Paired browser", "code": code})
        assert paired.status_code == 200 and paired.json()["authenticated"]
        assert peer.get(f"{API}/conversations").status_code == 200
        assert peer.post(GPU, json={"paused": True}).status_code == 403
    finally:
        peer.close()

    assert calls == []


def test_gpu_pause_keeps_history_replay_and_cpu_speech_available(prime, monkeypatch):
    _, runtime, client, calls = prime
    local_sign_in(client)
    runtime.ready.update(inference_ready=True, memory_ready=True, asr_ready=True, tts_ready=True, stage="ready")
    conversation = runtime.history.create()
    conversation_id = conversation["id"]
    path = f"{API}/conversations/{conversation_id}"
    previous_text = "Previously answered question."
    previous_reply = "Existing reply can be read while paused."
    previous_id = str(uuid4())
    previous_turn = runtime.history.begin(conversation_id, previous_id, previous_text)
    runtime.history.finish(conversation_id, previous_id, "complete", previous_reply, private=False)

    output = BytesIO()
    with wave.open(output, "wb") as audio:
        audio.setparams((1, 2, 24000, 0, "NONE", ""))
        audio.writeframes(bytes(4800))
    sound = output.getvalue()

    async def synthesize(text, user_text):
        assert (text, user_text) == (previous_reply, previous_text)
        return sound

    async def unexpected_transcription(_audio):
        pytest.fail("ASR was dispatched while the GPU was paused")

    monkeypatch.setattr(runtime, "speech", synthesize)
    monkeypatch.setattr(runtime, "transcribe", unexpected_transcription)
    monkeypatch.setattr(runtime, "accept", lambda *_: pytest.fail("A turn reached inference while paused"))

    paused = client.post(GPU, json={"paused": True}, headers=ORIGIN)
    assert paused.status_code == 202
    assert paused.json()["gpu_state"] == "paused" and paused.json()["gpu_control"] is True
    assert calls == [True]

    assert client.get("/health/live").json()["process_alive"] is True
    readiness = client.get("/health/ready")
    assert readiness.status_code == 503 and readiness.json()["ready"] is False
    status = client.get(f"{API}/status").json()
    assert status["inference_ready"] is False and status["asr_ready"] is False
    assert status["memory_ready"] is True and status["tts_ready"] is True

    thread = client.get(path)
    assert thread.status_code == 200
    assert [message["text"] for message in thread.json()["messages"]] == [previous_text, previous_reply]
    replay = client.post(f"{path}/stream", headers=ORIGIN, json={"text": previous_text, "request_id": previous_id})
    assert replay.status_code == 200
    assert replay.headers["content-type"].startswith("text/event-stream")
    assert "event: delta" in replay.text and previous_reply in replay.text

    new_turn = client.post(f"{path}/stream", headers=ORIGIN,
                           json={"text": "A new question.", "request_id": str(uuid4())})
    assert new_turn.status_code == 503
    assert len(runtime.history.turns(conversation_id)) == 1
    transcript = client.post(f"{API}/transcribe", headers={**ORIGIN, "Content-Type": "application/octet-stream"},
                             content=bytes(3200))
    assert transcript.status_code == 503

    playback = client.post(f"{API}/speech", headers=ORIGIN,
                           json={"conversation_id": conversation_id, "message_id": previous_turn["assistant_id"]})
    assert playback.status_code == 200
    assert playback.headers["content-type"] == "audio/wav" and playback.content == sound

    resumed = client.post(GPU, json={"paused": False}, headers=ORIGIN)
    assert resumed.status_code == 202 and resumed.json()["gpu_state"] == "active"
    assert calls == [True, False]
    assert client.get("/health/ready").status_code == 200


def test_gpu_toggle_rechecks_session_after_request_body(prime):
    app, _, _, calls = prime

    async def exercise():
        transport = httpx.ASGITransport(app=app, client=("127.0.0.1", 50702))
        async with (httpx.AsyncClient(transport=transport, base_url=LOCAL) as owner,
                    httpx.AsyncClient(transport=transport, base_url=LOCAL) as stale):
            owner_session = await owner.post(f"{API}/local-session", json={"name": "Owner"}, headers=ORIGIN)
            stale_session = await stale.post(f"{API}/local-session", json={"name": "Stale"}, headers=ORIGIN)
            assert owner_session.status_code == stale_session.status_code == 200
            stale_device = stale_session.json()["device"]["id"]
            upload_started = asyncio.Event()
            finish_upload = asyncio.Event()

            async def delayed_toggle():
                upload_started.set()
                await asyncio.wait_for(finish_upload.wait(), timeout=3)
                yield b'{"paused":true}'

            request = asyncio.create_task(stale.post(
                GPU, headers={**ORIGIN, "Content-Type": "application/json"}, content=delayed_toggle(),
            ))
            try:
                await asyncio.wait_for(upload_started.wait(), timeout=3)
                assert (await owner.delete(f"{API}/devices/{stale_device}", headers=ORIGIN)).status_code == 204
            finally:
                finish_upload.set()
                result = await asyncio.wait_for(request, timeout=3)
            assert result.status_code == 401

    asyncio.run(exercise())
    assert calls == []
