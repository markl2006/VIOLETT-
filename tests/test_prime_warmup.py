import asyncio
from collections import Counter
from types import SimpleNamespace

from violett import prime_runtime


def test_transient_warmup_failure_recovers_without_reloading_ready_components(tmp_path, monkeypatch, caplog):
    runtime = prime_runtime.PrimeRuntime(tmp_path, access=None)
    monkeypatch.setattr(prime_runtime, "WARMUP_RETRY_DELAYS", (0, 0, 0))
    attempts = Counter()

    def load_whisper():
        attempts["whisper"] += 1

    def load_qwen():
        attempts["qwen"] += 1
        if attempts["qwen"] == 1:
            raise RuntimeError("Private diagnostic context")
        runtime.engine = SimpleNamespace(get_whisper=load_whisper)

    def check_memory():
        attempts["memory"] += 1
        if attempts["memory"] < 3:
            raise OSError("Temporary vault failure")

    async def warm_speech():
        attempts["speech"] += 1

    monkeypatch.setattr(runtime, "_load_qwen", load_qwen)
    monkeypatch.setattr(runtime, "_check_memory", check_memory)
    monkeypatch.setattr(runtime, "_warm_speech", warm_speech)
    asyncio.run(runtime._warm())

    assert attempts == {"qwen": 2, "memory": 3, "whisper": 1, "speech": 1}
    assert runtime.ready["inference_ready"] and runtime.ready["memory_ready"]
    assert runtime.ready["asr_ready"] and runtime.ready["tts_ready"]
    assert runtime.ready["stage"] == "ready"
    assert "RuntimeError" in caplog.text
    assert "Private diagnostic context" not in caplog.text


def test_exhausted_model_retries_leave_memory_and_speech_status_truthful(tmp_path, monkeypatch):
    runtime = prime_runtime.PrimeRuntime(tmp_path, access=None)
    monkeypatch.setattr(prime_runtime, "WARMUP_RETRY_DELAYS", (0, 0))
    attempts = []

    def load_qwen():
        attempts.append("model")
        raise FileNotFoundError

    async def warm_speech():
        return

    monkeypatch.setattr(runtime, "_load_qwen", load_qwen)
    monkeypatch.setattr(runtime, "_check_memory", lambda: None)
    monkeypatch.setattr(runtime, "_warm_speech", warm_speech)
    asyncio.run(runtime._warm())

    assert attempts == ["model", "model"]
    assert not runtime.ready["inference_ready"] and not runtime.ready["asr_ready"]
    assert runtime.ready["memory_ready"] and runtime.ready["tts_ready"]
    assert runtime.ready["stage"] == "inference_unavailable"
