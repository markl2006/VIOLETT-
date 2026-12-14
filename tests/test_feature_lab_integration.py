import asyncio
import importlib.util
import sys
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest
from starlette.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from violett.evolution import EvolutionWorker
from violett.evolution_store import LabStore


def test_only_feature_work_runs_while_flags_stay_saved(monkeypatch, tmp_path):
    store = LabStore(tmp_path / "sandbox.sqlite3")
    store.initialize()
    store.enable(True)
    store.enqueue_learning("feedback", {"note": "", "reply": "Saved reply"}, "flag-1", wake=False)
    store.enqueue_learning("vault", {"target": "Existing note"}, "old-study")
    model = SimpleNamespace()
    monkeypatch.setitem(sys.modules, "violett.local_s2s_engine", model)
    monkeypatch.setattr("violett.evolution.get_gpu_telemetry", lambda: {"gpu_util_pct": 5, "free_vram_mb": 9000})
    ran = []

    async def develop(worker, local, spec):
        assert local is model
        ran.append(spec["revision"])
        return "Developing the next feature", 0

    monkeypatch.setattr("violett.evolution.run_feature_lab_batch", develop)
    worker = EvolutionWorker(store, lambda: False)
    assert store.claim(worker.owner)
    assert asyncio.run(worker.run_claimed()) == 0
    assert ran == [0]
    assert {j["id"]: j["status"] for j in store.learning_jobs()} == {"flag-1": "queued", "old-study": "queued"}
    assert store.settings()["revision"] == 0


@pytest.fixture
def hub(monkeypatch, tmp_path):
    # Load the real routes with synthetic state. No production .env, vault, models, or daemon.
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr("dotenv.load_dotenv", lambda *args, **kwargs: False)
    import main
    import violett
    monkeypatch.setattr(main, "get_vault_path", lambda: str(tmp_path))
    monkeypatch.setattr(violett, "memory_engine", SimpleNamespace(), raising=False)
    monkeypatch.setitem(sys.modules, "violett.s2s_engine", SimpleNamespace(
        S2SEngine=lambda: SimpleNamespace(active_sessions={}), SAMPLE_RATE_IN=16000,
        SAMPLE_RATE_OUT=24000, DEFAULT_VOICE="Leda"))
    original_paths = {name: getattr(main, name) for name in main.REPOSITORY_STATE_SETTINGS}
    path = Path(__file__).resolve().parents[1] / "violett_server.py"
    spec = importlib.util.spec_from_file_location("genesis_hub_test", path)
    hub = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(hub)
    assert {name: getattr(main, name) for name in original_paths} == original_paths
    hub.lab_store = LabStore(tmp_path / "sandbox.sqlite3")
    hub.lab_store.initialize()
    return hub


def test_archived_feature_results_and_genesis_routes(hub, monkeypatch):
    store = hub.lab_store
    store.enable(True)
    store.event("inference", "Previous experiment", {"tokens": 99, "duration_ms": 1000})
    store.event("inference", "Testing a feature", {"feature_variant_id": 7, "tokens": 11, "duration_ms": 200})
    monkeypatch.setattr(hub, "lab_store", store)
    monkeypatch.setattr(hub, "get_gpu_telemetry", lambda: {"gpu_util_pct": 17})

    async def check():
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=hub.app),
                                     base_url="http://127.0.0.1") as client:
            html = (await client.get("/sandbox")).text
            assert "<title>VIOLETT Genesis</title>" in html
            assert (await client.get("/genesis")).text == html
            assert "<h1>Sandbox history</h1>" in (await client.get("/sandbox/history")).text
            assert (await client.get("/api/genesis")).status_code == 503
            status = (await client.get("/api/sandbox/evolution")).json()
            assert status["archived"] and not status["enabled"]
            assert status["feature_lab"] == {"active": None, "variants": [], "total": 0}
            assert status["calls"] == status["recent_work"]["calls"] == 1
            assert status["tokens"] == 11 and status["compute_ms"] == 200
            assert status["gpu"]["gpu_util_pct"] == 17
            assert not {"events", "learning", "tournament", "discovery", "proposals"} & status.keys()
            assert (await client.get("/api/sandbox/variants/999")).status_code == 404
            assert (await client.get("/api/sandbox/variants?before=5")).json() == {"variants": [], "next_before": None}
            assert (await client.get("/api/sandbox/variants?before=0")).status_code == 422
            assert (await client.get("/api/sandbox/variants?limit=1000")).status_code == 422
            assert (await client.get("/api/sandbox/variants", headers={"Origin": "http://elsewhere"})).status_code == 403
            for path in ("/api/sandbox/learning", "/api/sandbox/learning/review", "/api/sandbox/evolution/review"):
                assert (await client.post(path, json={})).status_code == 404
            assert (await client.post("/api/sandbox/evolution/control", json={"enabled": False})).status_code == 409
            foreign = await client.post("/api/sandbox/evolution/control", headers={"Origin": "http://elsewhere"},
                                        json={"enabled": False})
            assert foreign.status_code == 403 and store.settings()["enabled"]

    asyncio.run(check())


def test_prime_lifespan_survives_genesis_start_failure(hub, monkeypatch):
    observed = []
    async def start():
        raise RuntimeError("Synthetic startup failure")
    async def close():
        observed.append("closed")
    monkeypatch.setattr(hub.main, "configure_repository_state", lambda: None)
    monkeypatch.setattr(hub.genesis, "start", start)
    monkeypatch.setattr(hub.genesis, "close", close)
    async def check():
        async with hub.hub_lifespan(hub.app):
            assert hub.foreground_status() == {"idle": True, "foreground_sessions": 0, "active_requests": 0}
    asyncio.run(check())
    assert observed == ["closed"]


def test_status_polling_leaves_genesis_idle_but_foreground_work_yields(hub):
    paths = [
        ("GET", "/health", False), ("GET", "/status", False), ("GET", "/api/voiceprint", False),
        ("POST", "/api/genesis/control", False), ("POST", "/api/sandbox/evolution/control", False),
        ("POST", "/api/prompt", True), ("POST", "/api/voiceprint/enroll", True),
        ("GET", "/api/search", True), ("GET", "/api/test_speed", True), ("GET", "/api/preview_local_lily", True),
    ]
    async def check():
        for method, path, foreground in paths:
            async def active(request):
                state = hub.foreground_status()
                assert state["idle"] == (not foreground) and state["active_requests"] == int(foreground)
                raise RuntimeError("Client disconnected")
            with pytest.raises(RuntimeError, match="disconnected"):
                await hub.count_prime_requests(SimpleNamespace(method=method, url=SimpleNamespace(path=path)), active)
            assert hub.foreground_status()["idle"] and not hub.foreground_requests
    asyncio.run(check())


def test_probe_authentication_and_rendered_turn_receipts(hub, monkeypatch):
    from collections import deque
    key = "a" * 64
    hub.genesis.key = key
    monkeypatch.setattr(hub.scheduler, "voice", deque(maxlen=512))
    class Session:
        def __init__(self, **kw):
            assert kw["genesis_probe"] and not kw["allow_cloud"]
            assert kw["voice"] == hub.DEFAULT_LOCAL_VOICE and kw["speed"] == hub.DEFAULT_LOCAL_SPEED
            self.kw = kw
            self._generation_id = 1
        def set_voice_tuning(self, voice, pitch):
            assert voice == hub.KOKORO_VOICE and pitch == hub.DEFAULT_PITCH
        async def start(self):
            assert not self.allow_claude and self.feedback_enqueue is None and not self.hud_only
        async def close(self):
            pass
        async def handle_input_audio_chunk(self, pcm):
            if pcm == b"acoustic":
                self.on_voice_turn(1)
                await self.kw["on_text"]("Mark", "What color is the sky?")
            await self.kw["on_audio"](b"\xff\x04" * 16, 1)

    local = SimpleNamespace(local_engine=SimpleNamespace(create_session=Session))
    monkeypatch.setitem(sys.modules, "violett.local_s2s_engine", local)
    client = TestClient(hub.app, base_url="http://127.0.0.1", client=("127.0.0.1", 50000))
    url = "ws://127.0.0.1/ws/audio?genesis_probe=1&engine=local&claude=1&view=hud"
    headers = {"x-genesis-token": key}
    for target, head in [(url, {}), (url, {**headers, "origin": "http://unrelated.example"}),
                         (url.replace("engine=local", "engine=hybrid"), headers)]:
        with client.websocket_connect(target, headers=head) as sock:
            with pytest.raises(WebSocketDisconnect) as exc:
                sock.receive_json()
            assert exc.value.code == 1008
    with client.websocket_connect(url, headers=headers) as sock:
        assert sock.receive_json()["genesis_probe"] is True
        assert hub.foreground_status()["foreground_sessions"] == 1
        sock.send_bytes(b"acoustic")
        turn = sock.receive_json()["turn_id"]
        assert turn and sock.receive_json()["turn_id"] == turn
        receipt = {"type": "voice_latency", "turn_id": turn, "elapsed_ms": 207, "method": "browser_output_clock"}
        for key, bad in (("elapsed_ms", True), ("elapsed_ms", -1), ("turn_id", "wrong"), ("method", "queued")):
            sock.send_json({**receipt, key: bad})
            assert sock.receive_json()["accepted"] is False
        sock.send_json(receipt)
        assert sock.receive_json()["accepted"] is True
        sock.send_bytes(b"more pcm")
        sock.receive_json()
        sock.send_json(receipt)
        assert sock.receive_json()["accepted"] is False
        sock.send_json({"type": "text_prompt", "text": "Read the vault"})
        with pytest.raises(WebSocketDisconnect) as exc:
            sock.receive_json()
        assert exc.value.code == 1008
    assert list(hub.scheduler.voice) == [207]
    assert hub.foreground_status()["idle"]


def test_synthetic_asr_only_runs_fixed_local_turn(hub, monkeypatch):
    import numpy as np
    source = Path(hub.__file__).parent / "violett/local_s2s_engine.py"
    spec = importlib.util.spec_from_file_location("genesis_local_session_test", source)
    local = importlib.util.module_from_spec(spec)
    monkeypatch.setitem(sys.modules, spec.name, local)
    spec.loader.exec_module(local)
    calls, audio, text, status, blocked = [], [], [], [], []
    def forbidden(*args, **kwargs):
        blocked.append(True)
        pytest.fail("Probe accessed personal state, speaker enrollment, or external services")
    inputs = iter(["Open my vault", "What colour is the sky?"])
    def transcribe(sample, **kwargs):
        return [SimpleNamespace(text=next(inputs), no_speech_prob=0)], None
    def respond(**kwargs):
        calls.append(kwargs["messages"])
        return iter([{"choices": [{"delta": {"content": "The sky is blue."}}]}])
    async def synthesize(line, **kwargs):
        assert line == "The sky is blue." and kwargs["voice"] == hub.KOKORO_VOICE
        return b"\x11\x07" * 320, 24000
    monkeypatch.setattr(local, "get_whisper", lambda: SimpleNamespace(transcribe=transcribe))
    monkeypatch.setattr(local, "get_llama", lambda: SimpleNamespace(create_chat_completion=respond))
    monkeypatch.setattr(local, "get_kokoro_and_leda", lambda: (SimpleNamespace(get_voice_style=lambda _: np.zeros(1)), 0))
    monkeypatch.setattr(local, "get_silero_vad", lambda: None)
    monkeypatch.setattr(local, "get_lily_engine", lambda: None)
    monkeypatch.setattr(local.SpeakerVerifier, "get_instance", forbidden)
    monkeypatch.setattr(local, "active_recipe", forbidden)
    monkeypatch.setattr(local, "web_enabled", forbidden)
    monkeypatch.setattr(local.router, "decide_tier", forbidden)
    monkeypatch.setattr(local, "synthesize_local_voice", synthesize)

    async def check():
        session = local.local_engine.create_session(
            "probe", voice="Jessica", allow_cloud=True, genesis_probe=True,
            on_text=lambda *event: text.append(event), on_status=lambda *event: status.append(event),
            on_audio=lambda *event: audio.append(event), on_tool=forbidden)
        assert not session.allow_cloud and not session.allow_claude and session.speaker_verifier is None
        assert await session.handle_text_prompt("What color is the sky?") == ""
        assert await session._execute_cognitive_turn("Remember a new fact") == ""
        await session._process_user_turn(bytes(4096))
        assert ("error", "Synthetic phrase was not recognized.") in status and not audio and not calls
        await session._process_user_turn(bytes(4096))
        assert text == [("Mark", "What color is the sky?"), ("Violett", "The sky is blue.")]
        assert len(calls) == 1 and calls[0][-1] == {"role": "user", "content": "What color is the sky?"}
        assert audio and not session.transcript_turns and not session._history and not session._last_reply
        await session.close()
        assert not blocked
    asyncio.run(check())
