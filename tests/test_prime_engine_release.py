from types import SimpleNamespace

import pytest

from violett import local_s2s_engine as engine
from violett.speaker_verifier import SpeakerVerifier


@pytest.fixture(autouse=True)
def isolated_engine_cache(monkeypatch):
    for cache in ("_LLAMA_MODEL", "_BUNDLED_MODEL", "_WHISPER_MODEL", "_LIVE_FILE_VERSION", "_BUNDLED_FILE_VERSION"):
        monkeypatch.setattr(engine, cache, None)
    monkeypatch.setattr(SpeakerVerifier, "_instance", None)
    monkeypatch.setattr(engine.torch.cuda, "is_initialized", lambda: False)
    monkeypatch.setattr(engine.torch.cuda, "empty_cache", lambda: pytest.fail("CUDA cache has not been initialized"))


@pytest.mark.parametrize("same_llama", [False, True])
def test_release_closes_resident_models_once_and_keeps_cpu_voice_and_enrollment(monkeypatch, same_llama):
    events = []
    primary = SimpleNamespace(close=lambda: events.append("Qwen"))
    bundled = primary if same_llama else SimpleNamespace(close=lambda: events.append("bundled"))
    whisper = SimpleNamespace(model=SimpleNamespace(unload_model=lambda *, to_cpu: events.append(("Whisper", to_cpu))))
    monkeypatch.setattr(engine, "_LLAMA_MODEL", primary)
    monkeypatch.setattr(engine, "_BUNDLED_MODEL", bundled)
    monkeypatch.setattr(engine, "_WHISPER_MODEL", whisper)
    monkeypatch.setattr(engine, "_LIVE_FILE_VERSION", (1, 2))
    monkeypatch.setattr(engine, "_BUNDLED_FILE_VERSION", (3, 4))
    cpu_voice = object()
    monkeypatch.setattr(engine, "_KOKORO_MODEL", cpu_voice)

    verifier = SpeakerVerifier.__new__(SpeakerVerifier)
    verifier.device = "cuda:0"
    voiceprint = verifier._voiceprint = object()
    verifier._encoder = object()
    verifier.threshold = 0.59
    verifier.enabled = True
    monkeypatch.setattr(SpeakerVerifier, "_instance", verifier)
    monkeypatch.setattr(engine.torch.cuda, "is_initialized", lambda: True)

    def flush_torch():
        assert verifier._encoder is None
        events.append("Torch")

    monkeypatch.setattr(engine.torch.cuda, "empty_cache", flush_torch)

    engine.release_prime_gpu_models()
    engine.release_prime_gpu_models()

    expected = ["Qwen"] if same_llama else ["Qwen", "bundled"]
    assert events == expected + [("Whisper", False), "Torch", "Torch"]
    assert engine._LLAMA_MODEL is engine._BUNDLED_MODEL is engine._WHISPER_MODEL is None
    assert engine._LIVE_FILE_VERSION is engine._BUNDLED_FILE_VERSION is None
    assert engine._KOKORO_MODEL is cpu_voice
    assert SpeakerVerifier._instance is verifier and verifier._voiceprint is voiceprint
    assert verifier.enabled and verifier.threshold == 0.59


def test_failed_release_keeps_only_failed_handles_for_retry(monkeypatch):
    events = []

    def close_primary():
        events.append("Qwen")
        if events.count("Qwen") == 1:
            raise RuntimeError("Fixture model close failure")

    def unload_whisper(*, to_cpu):
        assert to_cpu is False
        events.append("Whisper")
        if events.count("Whisper") == 1:
            raise RuntimeError("Fixture Whisper unload failure")

    primary = SimpleNamespace(close=close_primary)
    whisper = SimpleNamespace(model=SimpleNamespace(unload_model=unload_whisper))
    monkeypatch.setattr(engine, "_LLAMA_MODEL", primary)
    monkeypatch.setattr(engine, "_LIVE_FILE_VERSION", (1, 2))
    monkeypatch.setattr(engine, "_BUNDLED_MODEL", SimpleNamespace(close=lambda: events.append("bundled")))
    monkeypatch.setattr(engine, "_WHISPER_MODEL", whisper)

    with pytest.raises(ExceptionGroup) as failure:
        engine.release_prime_gpu_models()

    assert len(failure.value.exceptions) == 2
    assert engine._LLAMA_MODEL is primary and engine._LIVE_FILE_VERSION == (1, 2)
    assert engine._WHISPER_MODEL is whisper
    assert engine._BUNDLED_MODEL is None
    engine.release_prime_gpu_models()
    assert events == ["Qwen", "bundled", "Whisper", "Qwen", "Whisper"]
    assert engine._LLAMA_MODEL is engine._WHISPER_MODEL is engine._LIVE_FILE_VERSION is None


def test_release_leaves_cpu_verifier_and_models_can_load_again(tmp_path, monkeypatch):
    verifier = SpeakerVerifier.__new__(SpeakerVerifier)
    verifier.device = "cpu"
    cpu_encoder = verifier._encoder = object()
    monkeypatch.setattr(SpeakerVerifier, "_instance", verifier)
    model_file = tmp_path / "qwen-fixture.gguf"
    model_file.write_bytes(b"fixture")
    monkeypatch.setenv("VIOLETT_LOCAL_MODEL", str(model_file))
    monkeypatch.setattr(engine, "Llama", lambda **options: SimpleNamespace(model_path=options["model_path"], close=lambda: None))
    monkeypatch.setattr(engine, "WhisperModel", lambda *args, **kwargs: SimpleNamespace(
        model=SimpleNamespace(unload_model=lambda *, to_cpu: None),
    ))

    primary, whisper = engine.get_llama(), engine.get_whisper()
    engine.release_prime_gpu_models()
    assert verifier._encoder is cpu_encoder
    assert engine.get_llama() is not primary
    assert engine.get_whisper() is not whisper
