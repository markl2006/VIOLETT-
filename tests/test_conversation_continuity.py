"""Check what the actual conversation paths send to inference, using only fictional data."""

import asyncio
from copy import deepcopy
from types import SimpleNamespace

import pytest

from memory import unified_memory


class RecordingModel:
    metadata = {"general.name": "fixture"}

    def __init__(self):
        self.calls = []
        self.reply = "Our sample uses a brass telescope."

    def create_chat_completion(self, **kwargs):
        self.calls.append(deepcopy(kwargs["messages"]))
        return iter([{"choices": [{"delta": {"content": self.reply}}]}])


@pytest.fixture
def hub(tmp_path, monkeypatch):
    import dotenv

    monkeypatch.setattr(dotenv, "load_dotenv", lambda *a, **kw: False)
    monkeypatch.setenv("VIOLETT_MEMORY_VAULT", str(tmp_path))
    monkeypatch.setenv("VIOLETT_WEB", "0")
    monkeypatch.setenv("HF_HUB_OFFLINE", "1")
    from violett import paths

    monkeypatch.setattr(paths, "IRIS_STATE_DIR", tmp_path / "iris")
    from violett import local_s2s_engine as local, memory_engine
    from violett.genesis.inference import InferenceScheduler

    monkeypatch.setattr(unified_memory, "DB_FILE", str(tmp_path / "fixture.sqlite3"))
    monkeypatch.setattr(unified_memory, "FACTS_FILE", str(tmp_path / "facts.json"))
    monkeypatch.setattr(unified_memory, "SESSIONS_DIR", str(tmp_path / "sessions"))
    monkeypatch.setattr(local, "inference_scheduler", InferenceScheduler())
    monkeypatch.setattr(local, "active_recipe", lambda: ())
    model = RecordingModel()
    asr = SimpleNamespace(transcribe=None)
    monkeypatch.setattr(local, "get_llama", lambda: model)
    monkeypatch.setattr(local, "get_whisper", lambda: asr)
    monkeypatch.setattr(local, "get_kokoro_and_leda", lambda: (SimpleNamespace(get_voice_style=lambda _: 0), 0))
    monkeypatch.setattr(local, "get_silero_vad", lambda: None)
    monkeypatch.setattr(local, "get_lily_engine", lambda: None)
    monkeypatch.setattr(local.SpeakerVerifier, "get_instance", lambda: SimpleNamespace(is_enrolled=lambda: False))
    monkeypatch.setattr(local.router, "api_key", None)

    async def skip_consolidation(*args, **kwargs):
        pass

    monkeypatch.setattr(memory_engine, "auto_consolidate_conversation_transcript", skip_consolidation)
    return SimpleNamespace(engine=local.LocalS2SEngine(), model=model, asr=asr, local=local)


def test_policy_followup_receives_prior_user_and_assistant_turns(hub):
    async def run():
        session = hub.engine.create_session("fictional-policy", personal_history=True)
        first = "Let's discuss how your guidance applies to the fictional telescope."
        assert await session.handle_text_prompt(first, mute_speech=True) == hub.model.reply
        question = "Yeah tell me a little more about your strict policies."
        await session.handle_text_prompt(question, mute_speech=True)
        assert hub.model.calls[-1][-3:] == [
            {"role": "user", "content": first},
            {"role": "assistant", "content": hub.model.reply},
            {"role": "user", "content": question},
        ]

    asyncio.run(run())


def test_local_recall_miss_checks_current_subject_before_generating(hub):
    async def run():
        session = hub.engine.create_session("fictional-current-recall", personal_history=True)
        statement = "The moon dial uses a topaz filter."
        await session.handle_text_prompt(statement, mute_speech=True)
        assert await session.handle_text_prompt("What do you remember about topaz?", mute_speech=True) == hub.model.reply
        assert any(m["content"] == statement for m in hub.model.calls[-1][:-1])
        unanswered = await session.handle_text_prompt("What do you remember about samphire?", mute_speech=True)
        assert "couldn't find" in unanswered
        assert len(hub.model.calls) == 2

    asyncio.run(run())


def test_normal_session_rest_and_reconnect_share_local_evidence_with_speaker_roles(hub):
    async def run():
        native = hub.engine.create_session("fictional-native", personal_history=True)
        decision = "For the Dayflower exhibit I picked ONYXBELL."
        suggestion = "My suggestion for the backup label is LARKCLOCK."
        hub.model.reply = suggestion
        await native.handle_text_prompt(decision, mute_speech=True)
        await native.close()

        question = "Which label did I choose for the Dayflower exhibit?"
        hub.model.reply = "You picked ONYXBELL."
        result = await hub.engine.process_text_prompt(question, personal_history=True)
        assert result["status"] == "ok" and result["reply"] == hub.model.reply
        messages = hub.model.calls[-1]
        assert any(m["role"] == "user" and decision in m["content"] for m in messages[:-1])
        assert any(m["role"] == "assistant" and suggestion in m["content"] for m in messages[:-1])
        assert messages[-1] == {"role": "user", "content": question}

        reconnect = hub.engine.create_session("fictional-reconnect", personal_history=True)
        await reconnect.handle_text_prompt("Where did we leave off?", mute_speech=True)
        assert any(question in m["content"] for m in hub.model.calls[-1][:-1])

        await reconnect.handle_text_prompt("How does photosynthesis work?", mute_speech=True)
        assert not any("Earlier session" in m["content"] for m in hub.model.calls[-1])

    asyncio.run(run())


def test_stopped_voice_is_silent_and_resumed_thought_replaces_earlier_fragment(hub):
    words = iter(("For the fictional Meridian mural", "use the green pigment.", "stop talking"))
    hub.asr.transcribe = lambda *a, **kw: ([SimpleNamespace(text=next(words), no_speech_prob=0)], None)

    async def run():
        session = hub.engine.create_session("fictional-voice", personal_history=True)
        session.hud_only = True
        pcm = bytes(4096)
        await session._process_user_turn(pcm)
        session.handle_barge_in()
        session._capture_voice_continuation()
        await session._process_user_turn(pcm)
        merged = "For the fictional Meridian mural use the green pigment."
        assert hub.model.calls[-1][-1] == {"role": "user", "content": merged}
        assert len(session.transcript_turns) == 2
        await session._process_user_turn(pcm)
        assert len(hub.model.calls) == 2
        rows = unified_memory.conversation_archive_context("Meridian", "elsewhere")
        assert [(r["exchange_index"], r["user"]) for r in rows] == [(0, merged)]
        assert unified_memory.conversation_archive_context("stop talking", "elsewhere") == []

    asyncio.run(run())


def test_synthetic_probe_and_opt_out_rest_never_consult_or_persist_personal_history(hub, monkeypatch):
    def forbidden(*args, **kwargs):
        pytest.fail("A nonpersonal session touched the conversation archive")

    monkeypatch.setattr(unified_memory, "conversation_archive_context", forbidden)
    monkeypatch.setattr(unified_memory, "checkpoint_conversation_exchange", forbidden)
    monkeypatch.setattr(unified_memory, "archive_session_transcript", forbidden)
    hub.asr.transcribe = lambda *a, **kw: ([SimpleNamespace(text="What color is the sky?", no_speech_prob=0)], None)

    async def run():
        await hub.engine.process_text_prompt("Describe a periscope.")
        probe = hub.engine.create_session("fixture-probe", genesis_probe=True, personal_history=True)
        probe.hud_only = True
        await probe._process_user_turn(bytes(4096))
        await probe.close()
        assert len(hub.model.calls) == 2
        assert hub.model.calls[-1][-1] == {"role": "user", "content": "What color is the sky?"}
        assert probe.transcript_turns == []

    asyncio.run(run())


def test_hybrid_route_excludes_earlier_session_and_derived_local_reply(hub, monkeypatch):
    cloud_calls = []

    async def cloud(model, messages, system, **kwargs):
        cloud_calls.append((messages, system))
        yield "Fixture implementation."

    monkeypatch.setattr(hub.local.router, "stream_claude", cloud)
    monkeypatch.setattr(hub.local.router, "api_key", "fictional-offline")

    async def run():
        await hub.engine.process_text_prompt("The Dayflower codename is ONYXBELL.", personal_history=True)
        hybrid = hub.engine.create_session("fixture-hybrid", allow_cloud=True, personal_history=True)
        hub.model.reply = "You called it ONYXBELL."
        await hybrid.handle_text_prompt("Which codename did we use for Dayflower?", mute_speech=True)
        assert any("ONYXBELL" in m["content"] for m in hub.model.calls[-1][:-1])
        question = "Implement a deterministic parser for Dayflower."
        assert await hybrid.handle_text_prompt(question, mute_speech=True) == "Fixture implementation."
        assert len(cloud_calls) == 1
        messages, system = cloud_calls[0]
        assert messages[-1] == {"role": "user", "content": question}
        assert "ONYXBELL" not in system
        assert all("ONYXBELL" not in m["content"] for m in messages)

    asyncio.run(run())
