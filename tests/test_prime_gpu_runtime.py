import asyncio
from types import SimpleNamespace

import pytest

from violett.prime_runtime import PrimeRuntime


def fake_engine(release, **operations):
    return SimpleNamespace(
        release_prime_gpu_models=release, inference_scheduler=SimpleNamespace(calls={"prime": 0}),
        **operations,
    )


def test_pause_drains_text_warmup_and_asr_then_resume_preserves_session(tmp_path, monkeypatch):
    runtime = PrimeRuntime(tmp_path, access=None)
    fresh_model = object()
    released = []
    stop_requests = []
    session = SimpleNamespace(llm=object(), stop_speaking=lambda: stop_requests.append("stop"))
    runtime.sessions["chat"] = session
    runtime.ready.update(model_loaded=True, inference_ready=True, memory_ready=True, asr_ready=True, tts_ready=True)
    runtime.engine = fake_engine(lambda: released.append("release"), get_llama=lambda: fresh_model,
                                 get_whisper=lambda: object())

    def load_model():
        runtime.ready["model_loaded"] = True

    monkeypatch.setattr(runtime, "_load_qwen", load_model)

    async def exercise():
        warm_done, turn_done = asyncio.Event(), asyncio.Event()
        runtime.warmup = asyncio.create_task(warm_done.wait())
        turn = SimpleNamespace(row={"conversation_id": "chat"}, task=asyncio.create_task(turn_done.wait()))
        runtime.active["chat"] = turn
        async with runtime.asr_lock:
            runtime.set_gpu_paused(True)
            assert runtime.gpu_state == "pausing" and turn.stop and stop_requests == ["stop"]
            assert (tmp_path / "gpu-paused").is_file()
            assert not runtime.status()["inference_ready"] and runtime.status()["tts_ready"]
            with pytest.raises(RuntimeError, match="Finish pausing"):
                runtime.set_gpu_paused(False)
            warm_done.set()
            turn_done.set()
            await asyncio.gather(runtime.warmup, turn.task)
            await asyncio.sleep(0)
            assert released == []
        await asyncio.wait_for(runtime.gpu_transition, 3)
        assert released == ["release"] and runtime.gpu_state == "paused"
        assert session.llm is None and not runtime.ready["model_loaded"]
        assert runtime.status()["tts_ready"]

        runtime.set_gpu_paused(False)
        assert runtime.gpu_state == "resuming" and not (tmp_path / "gpu-paused").exists()
        await asyncio.wait_for(runtime.warmup, 3)
        assert runtime.status()["inference_ready"] and runtime.status()["asr_ready"]
        assert runtime._session("chat") is session and session.llm is fresh_model

    asyncio.run(exercise())


def test_paused_host_reopens_with_only_cpu_warmup(tmp_path, monkeypatch):
    (tmp_path / "gpu-paused").touch()
    runtime = PrimeRuntime(tmp_path, access=None)
    cpu_checks = []

    def unexpected_gpu():
        pytest.fail("The paused host initialized a GPU model.")

    async def warm_voice():
        cpu_checks.append("speech")

    monkeypatch.setattr(runtime, "_load_qwen", unexpected_gpu)
    monkeypatch.setattr(runtime, "_check_memory", lambda: cpu_checks.append("memory"))
    monkeypatch.setattr(runtime, "_warm_speech", warm_voice)
    asyncio.run(runtime._warm())

    assert cpu_checks == ["memory", "speech"]
    assert runtime.status()["process_alive"] and runtime.status()["tts_ready"]
    assert runtime.gpu_state == "paused" and runtime.engine is None


def test_failed_native_unload_keeps_gpu_blocked_and_can_be_retried(tmp_path):
    runtime = PrimeRuntime(tmp_path, access=None)
    attempts = []

    def release():
        attempts.append("release")
        if len(attempts) == 1:
            raise RuntimeError("Native release failed")

    runtime.engine = fake_engine(release)
    runtime.ready.update(inference_ready=True, asr_ready=True)

    async def exercise():
        runtime.set_gpu_paused(True)
        await asyncio.wait_for(runtime.gpu_transition, 3)
        assert runtime.gpu_state == "pause_failed"
        assert (tmp_path / "gpu-paused").is_file() and not runtime.status()["inference_ready"]
        runtime.set_gpu_paused(True)
        await asyncio.wait_for(runtime.gpu_transition, 3)
        assert runtime.gpu_state == "paused" and attempts == ["release", "release"]

    asyncio.run(exercise())
