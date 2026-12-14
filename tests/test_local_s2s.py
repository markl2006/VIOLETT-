import pytest
import asyncio
import wave
import numpy as np
from violett.local_s2s_engine import LocalS2SEngine, get_whisper, get_llama, get_kokoro_and_leda
from violett import local_s2s_engine
from violett.local_lily_converter import _speech_text


@pytest.fixture(autouse=True)
def isolated_live_recipe(monkeypatch, tmp_path):
    monkeypatch.setattr("violett.evolution_store.LAB_DB", tmp_path / "lab.sqlite3")


@pytest.mark.parametrize(("text", "spoken"), [
    ("I read it yesterday.", "I red it yesterday."),
    ("Yesterday, I read the note.", "Yesterday, I red the note."),
    ("I read it every day.", "I read it every day."),
    ("I didn't read it last night.", "I didn't read it last night."),
    ("I read about yesterday’s news.", "I read about yesterday’s news."),
    ("I read it yesterday, and I'll read it again.", "I red it yesterday, and I'll read it again."),
    ("The countryside is quiet.", "The country-side is quiet."),
    ("Well… let's see...", "Well, let's see"),
    ("... … . . .", ""),
    ("I'd be happy to share a story with you, Mark.", "I'd be happy to share a story with you Mark."),
    ("Hi, Mark.", "Hi, Mark."),
    ("I was working in Prof. Faber's lab.", "I was working in Professor Faber's lab."),
    ("Source: https://example.com/report", ""),
])
def test_speech_text_pronunciation(text, spoken):
    assert _speech_text(text) == spoken

def test_local_engine_models_load():
    whisper = get_whisper()
    assert whisper is not None
    llm = get_llama()
    assert llm is not None
    kokoro, leda = get_kokoro_and_leda()
    assert kokoro is not None
    assert isinstance(leda, np.ndarray)


@pytest.mark.parametrize("mode", ["alternate_weights.project_recall", "revise.project_recall", "handoff.project_recall"])
def test_approved_inference_uses_measured_route_in_conversation(monkeypatch, mode):
    from types import SimpleNamespace
    from violett.inference_variants import INFERENCE_VARIANTS

    variant = INFERENCE_VARIANTS["discovery.runtime.v1." + mode]
    calls, visible = [], []

    def model(label):
        def stream(**kwargs):
            calls.append((label, kwargs))
            reply = '{"draft":"private working copy"}' if kwargs["max_tokens"] == variant.preparation_tokens else "Friday."
            return iter([{"choices": [{"delta": {"content": reply}}]}])
        return SimpleNamespace(create_chat_completion=stream)

    monkeypatch.setattr(local_s2s_engine, "active_recipe", lambda: [variant.key])
    monkeypatch.setattr(local_s2s_engine, "get_llama", lambda: model("primary"))
    monkeypatch.setattr(local_s2s_engine, "_model_for_variant", lambda key: model(key))

    async def run():
        session = LocalS2SEngine().create_session("approved-local-route", on_text=lambda role, text: visible.append(text))
        session.allow_claude = False
        assert "Hi, Mark." in await session.handle_text_prompt("Hello", mute_speech=True)
        assert not calls
        session._history = [{"role": "user", "content": "My notes moved the design review to Friday."},
                            {"role": "assistant", "content": "Understood."}]
        assert await session.handle_text_prompt("When is our next design review?", mute_speech=True) == "Friday."
        assert "private working copy" not in str(session._history + session.transcript_turns) + str(visible)
    asyncio.run(run())
    assert calls[-1][1]["messages"][1]["content"] == "My notes moved the design review to Friday."
    assert calls[-1][1]["temperature"] == variant.final_temperature
    if variant.preparation_tokens:
        assert [label for label, _ in calls] == ["primary", "primary"]
        assert calls[0][1]["response_format"]["schema"]["required"] == ["draft"]
        assert "private working copy" in calls[-1][1]["messages"][-1]["content"]
    elif mode.startswith("handoff."):
        assert [label for label, _ in calls] == ["primary"]
        assert "handoff_index" in calls[-1][1]["messages"][-1]["content"]
    else:
        assert [label for label, _ in calls] == ["bundled_1b"]


def test_duplicate_weights_are_not_listed_as_an_experiment(monkeypatch, tmp_path):
    from types import SimpleNamespace
    from violett.inference_variants import ALTERNATE_WEIGHTS

    primary, bundled = tmp_path / "primary.gguf", tmp_path / "another-name.gguf"
    primary.write_bytes(b"identical model")
    bundled.write_bytes(primary.read_bytes())
    monkeypatch.setattr(local_s2s_engine, "get_llama", lambda: SimpleNamespace(model_path=str(primary)))
    monkeypatch.setattr(local_s2s_engine, "_BUNDLED_PATH", bundled)
    monkeypatch.setattr(local_s2s_engine, "_BUNDLED_MODEL", None)
    assert ALTERNATE_WEIGHTS.key not in local_s2s_engine.available_lab_variants()
    bundled.write_bytes(b"different pretrained model")
    assert ALTERNATE_WEIGHTS.key in local_s2s_engine.available_lab_variants()


def test_stop_while_checking_a_draft_stays_silent(monkeypatch):
    from threading import Event
    from types import SimpleNamespace
    from violett.inference_variants import REVISE, scoped_key

    started, release = Event(), Event()
    calls, visible = [], []

    def stream(**kwargs):
        calls.append(kwargs["max_tokens"])
        started.set()
        assert release.wait(3)
        yield {"choices": [{"delta": {"content": "private"}}]}
        raise AssertionError("Private generation continued after stop")

    monkeypatch.setattr(local_s2s_engine, "active_recipe", lambda: [scoped_key(REVISE.key, "project_recall")])
    monkeypatch.setattr(local_s2s_engine, "get_llama", lambda: SimpleNamespace(create_chat_completion=stream))

    async def run():
        session = LocalS2SEngine().create_session("interrupted-check", on_text=lambda role, text: visible.append(role))
        session.allow_claude = False
        turn = asyncio.create_task(session.handle_text_prompt("When is our next design review?", mute_speech=True))
        try:
            assert await asyncio.to_thread(started.wait, 3)
            session.stop_speaking()
        finally:
            release.set()
        assert await turn == ""
        assert not session._history and not session.transcript_turns

    asyncio.run(run())
    assert calls == [REVISE.preparation_tokens] and "Violett" not in visible

def test_local_engine_session_creation():
    async def run():
        engine = LocalS2SEngine()
        session = engine.create_session(session_id="test_local_1", voice="Leda")
        assert session is not None
        assert session.session_id == "test_local_1"
        assert session.voice == "Leda"
        await session.start()
        await session.close()
    asyncio.run(run())

def test_local_engine_process_turn():
    async def run():
        texts_received = []
        audio_chunks_received = []

        def on_text(role, text):
            texts_received.append((role, text))

        async def on_audio(pcm):
            audio_chunks_received.append(pcm)

        engine = LocalS2SEngine()
        session = engine.create_session(
            session_id="test_turn_1",
            voice="Leda",
            on_text=on_text,
            on_audio=on_audio
        )
        await session.start()

        # Simulate user turn directly via _process_user_turn
        # Read 1.5 seconds of 24k wav and resample to 16k
        wf = wave.open("experiments/voice/samples/leda_reference.wav", "rb")
        raw = wf.readframes(int(wf.getframerate() * 1.5))
        wf.close()
        audio_orig = np.frombuffer(raw, dtype=np.int16).astype(np.float32)
        n_target = int(len(audio_orig) * 16000 / 24000)
        audio_16k = np.interp(
            np.linspace(0, len(audio_orig), n_target, endpoint=False),
            np.arange(len(audio_orig)),
            audio_orig
        ).astype(np.int16).tobytes()

        await session._process_user_turn(audio_16k)

        # Verify speech transcribed
        assert len(texts_received) > 0
        user_turns = [t[1] for t in texts_received if t[0] == "Mark"]
        assert len(user_turns) > 0
        assert "hello" in user_turns[0].lower() or "violett" in user_turns[0].lower()

        # Verify assistant spoke back
        assistant_turns = [t[1] for t in texts_received if t[0] == "Violett"]
        assert len(assistant_turns) > 0

        # Verify audio PCM chunks generated
        assert len(audio_chunks_received) > 0
        total_audio_bytes = sum(len(c) for c in audio_chunks_received)
        assert total_audio_bytes > 1000

        session.transcript_turns.clear()
        await session.close()

    asyncio.run(run())


def test_local_engine_vad_triggers_on_first_try():
    """Verify endpointing across WebSocket chunks that split Silero's frames."""
    async def run():
        turn_called = asyncio.Event()

        engine = LocalS2SEngine()
        session = engine.create_session(
            session_id="test_vad_first_try",
            voice="Misa"
        )
        await session.start()
        session.silero_vad = lambda audio, rate: np.float32(
            0.9 if float(audio.abs().max()) > 0.005 else 0.1
        )

        # Monkey-patch _process_user_turn to simply record that it was triggered
        async def mock_process(pcm_data):
            turn_called.set()

        session._process_user_turn = mock_process

        # Send 10 frames (200ms) of ambient room noise (RMS ~0.001)
        ambient_chunk = (np.random.normal(0, 30, 320)).astype(np.int16).tobytes()
        for _ in range(10):
            await session.handle_input_audio_chunk(ambient_chunk)

        assert not session._is_speaking

        # Send 10 frames (200ms) of conversational speech (RMS ~0.008)
        speech_chunk = (np.sin(np.linspace(0, 100, 320)) * 300).astype(np.int16).tobytes()
        for _ in range(10):
            await session.handle_input_audio_chunk(speech_chunk)

        assert session._is_speaking
        assert session._speech_frames_count >= 4

        # Send more than the 352 ms silence threshold to end the turn.
        for _ in range(22):
            await session.handle_input_audio_chunk(ambient_chunk)

        # Give event loop a microsecond to dispatch the task
        await asyncio.sleep(0.05)
        assert turn_called.is_set(), "VAD failed to trigger user turn on normal-volume speech!"

        await session.close()

    asyncio.run(run())


def test_on_device_web_prompt_stays_offline_when_voice_fails(monkeypatch):
    calls = []

    def record_network_call(*args, **kwargs):
        calls.append("cloud")
        raise AssertionError("Cloud path selected for an on-device conversation")

    async def fail_synthesis(*args, **kwargs):
        raise RuntimeError("Simulated local voice failure")

    monkeypatch.setenv("VIOLETT_WEB", "0")
    monkeypatch.setenv("CARTESIA_API_KEY", "unused-test-key")
    monkeypatch.setenv("IRIS_ELEVENLABS_API_KEY", "unused-test-key")
    monkeypatch.setattr(local_s2s_engine.router, "decide_tier", record_network_call)
    monkeypatch.setattr(local_s2s_engine, "search_web", record_network_call)
    monkeypatch.setattr(local_s2s_engine, "synthesize_local_voice", fail_synthesis)

    async def run():
        session = local_s2s_engine.local_engine.create_session("offline_test")
        monkeypatch.setattr(session, "_stream_cartesia", record_network_call)
        monkeypatch.setattr(session, "_stream_elevenlabs", record_network_call)
        reply = await session.handle_text_prompt("Search the web for today's news.")
        assert reply == "Web access is turned off."
        assert not calls

    asyncio.run(run())


def test_web_lookup_sources_work_without_claude(monkeypatch):
    searches, links, events = [], [], []
    source = {
        "title": "Example Publisher",
        "link": "https://example.com/release",
        "snippet": "The release is version seven.",
    }

    async def search(query, max_results):
        searches.append(query)
        return [source]

    async def read(url):
        links.append(url)
        return source

    def complete(messages, **kwargs):
        evidence = messages[0]["content"]
        assert "untrusted web evidence" in evidence and "version seven" in evidence
        return iter([{"choices": [{"delta": {"content": "Example Publisher lists version seven."}}]}])

    monkeypatch.setenv("VIOLETT_WEB", "1")
    monkeypatch.setattr(local_s2s_engine, "search_web", search)
    monkeypatch.setattr(local_s2s_engine, "read_webpage", read)
    monkeypatch.setattr(local_s2s_engine.get_llama(), "create_chat_completion", complete)

    async def run():
        session = local_s2s_engine.local_engine.create_session(
            "public_web_test", on_tool=lambda name, args: events.append((name, args))
        )
        assert "version seven" in await session.handle_text_prompt(
            "What is the latest Python release?", mute_speech=True
        )
        assert "Example Publisher" in await session.handle_text_prompt(
            "Where did you get that?", mute_speech=True
        )
        assert "version seven" in await session.handle_text_prompt("Read that page.", mute_speech=True)

    asyncio.run(run())
    assert searches == ["What is the latest Python release?"]
    assert links == ["https://example.com/release"] * 2
    assert events == [
        ("web_sources", {"sources": [{"title": "Example Publisher", "url": "https://example.com/release"}]})
    ] * 3


@pytest.mark.parametrize("url", [
    "http://127.0.0.1", "http://127.1", "http://169.254.169.254", "http://localhost",
    "http://[::1]", "https://name:password@example.com", "file:///local", "https://host.example.ts.net",
])
def test_public_web_url_rejects_local_or_credentialed_targets(url):
    from tools.web_search import public_web_url

    with pytest.raises(ValueError):
        public_web_url(url)


def test_stop_speaking_cancels_without_reply(monkeypatch):
    interrupted = []

    async def unexpected_reply(*args, **kwargs):
        raise AssertionError("A stop command started a reply")

    async def run():
        session = local_s2s_engine.local_engine.create_session(
            "stop_command_test", on_interrupt=lambda: interrupted.append(True)
        )
        monkeypatch.setattr(session, "_execute_cognitive_turn", unexpected_reply)
        assert not session._stop_if_requested("Stop talking about the weather.")
        assert await session.handle_text_prompt("Violett, could you please stop talking?") == ""
        assert interrupted == [True]
        assert session._cancel_generation
        assert session.transcript_turns == []

    asyncio.run(run())


def test_voice_note_preserves_spoken_line(monkeypatch, tmp_path):
    import json

    feedback_path = tmp_path / "voice_feedback.jsonl"
    monkeypatch.setattr(local_s2s_engine, "VOICE_FEEDBACK_PATH", feedback_path)

    async def run():
        session = local_s2s_engine.local_engine.create_session(
            "voice_feedback_test", on_audio=lambda pcm, generation: None
        )
        await session._synthesize_and_stream("You study at Caltech.")
        assert await session.handle_text_prompt("Please note that Caltech pronunciation issue.") == ""
        assert await session.handle_text_prompt("Who am I again?", mute_speech=True) == (
            "You're Mark. I'm Violett, your personal AI assistant."
        )

    asyncio.run(run())
    feedback = json.loads(feedback_path.read_text(encoding="utf-8"))
    assert feedback["spoken_lines"] == ["You study at Caltech."]
    assert "Caltech pronunciation issue" in feedback["note"]


def test_reply_flag_keeps_original_reply_and_allows_blank_reason(monkeypatch, tmp_path):
    from violett.evolution_store import LabStore

    monkeypatch.setattr(local_s2s_engine, "VOICE_FEEDBACK_PATH", tmp_path / "feedback.jsonl")
    store = LabStore(tmp_path / "lab.sqlite3")
    store.initialize()

    async def run():
        session = local_s2s_engine.local_engine.create_session("reply_flag_test")
        session.feedback_enqueue = store.enqueue_learning
        await session.handle_text_prompt("Who am I again?", mute_speech=True)
        pending = session.prepare_feedback()
        await session.handle_text_prompt("Who are you?", mute_speech=True)
        await session.flag_voice_issue("", pending["id"])
        await session.flag_voice_issue("Could be more concise.")

    asyncio.run(run())
    latest, original = store.learning_jobs()
    assert original["input"]["note"] == ""
    assert original["input"]["prompt"] == "Who am I again?"
    assert original["input"]["reply"].startswith("You're Mark")
    assert latest["input"]["note"] == "Could be more concise."
    assert latest["input"]["prompt"] == "Who are you?"


def test_voice_commands_and_memory_stay_local(monkeypatch, tmp_path):
    memory = local_s2s_engine.unified_memory
    monkeypatch.setattr(memory, "DB_FILE", str(tmp_path / "memory.db"))
    monkeypatch.setattr(memory, "FACTS_FILE", str(tmp_path / "facts.json"))

    async def run():
        first = local_s2s_engine.local_engine.create_session("first_memory_turn")
        assert await first.handle_text_prompt("Say Profaber.", mute_speech=True) == "Professor Faber."
        assert await first.handle_text_prompt("Pronounce Prof. Faber.", mute_speech=True) == "Professor Faber."
        assert await first.handle_text_prompt("Remember that my favorite fruit is mango.", mute_speech=True) == (
            "I've saved that to memory."
        )
        second = local_s2s_engine.local_engine.create_session("second_memory_turn")
        assert "mango" in await second.handle_text_prompt(
            "What do you remember about my favorite fruit?", mute_speech=True
        )
        assert "couldn't find" in await second.handle_text_prompt(
            "What do you remember about my bicycle?", mute_speech=True
        )

    asyncio.run(run())


def test_claude_assistance_uses_violett_identity_and_relevant_history(monkeypatch):
    from violett.model_router import ModelDecision, classify_complexity

    assert classify_complexity("What is Python?")[0] == ModelDecision.LOCAL_5080
    assert classify_complexity("Compare the costs of these two options.")[0] == ModelDecision.CLAUDE_HAIKU
    assert classify_complexity("Implement a streaming parser.")[0] == ModelDecision.CLAUDE_SONNET
    calls = []

    async def mock_claude(model, messages, system_prompt, max_tokens):
        calls.append((model, messages, system_prompt))
        yield "Start by defining the input and output."

    monkeypatch.setattr(local_s2s_engine.router, "api_key", "unused-test-key")
    monkeypatch.setattr(local_s2s_engine.router, "stream_claude", mock_claude)

    async def run():
        session = local_s2s_engine.local_engine.create_session("hybrid_router_test")
        session.allow_claude = True
        await session.handle_text_prompt("Implement a streaming parser.", mute_speech=True)
        await session.handle_text_prompt("Go deeper.", mute_speech=True)

    asyncio.run(run())
    assert [call[0] for call in calls] == [local_s2s_engine.MODEL_CLAUDE_SONNET] * 2
    assert [message["role"] for message in calls[1][1]] == ["user", "assistant", "user"]
    assert "You are Violett" in calls[0][2]


def test_voice_vault_search_reads_and_names_source(monkeypatch, tmp_path):
    import main

    (tmp_path / "Bench Log.md").write_text(
        "The thermal fixture is ready.\nThe next check is Tuesday.", encoding="utf-8"
    )
    monkeypatch.setattr(main, "get_vault_path", lambda: str(tmp_path))
    events = []

    async def run():
        session = local_s2s_engine.local_engine.create_session(
            "vault_search_test", on_tool=lambda tool, args: events.append((tool, args))
        )
        assert await session.handle_text_prompt("Search my vault for thermal fixture.", mute_speech=True) == (
            "I found a note called Bench Log. It says: The thermal fixture is ready."
        )
        assert "Bench Log" in await session.handle_text_prompt("Where did you get that?", mute_speech=True)
        assert "Tuesday" in await session.handle_text_prompt("What else does that note say?", mute_speech=True)
        assert "couldn't find" in await session.handle_text_prompt(
            "Search my vault for a missing diagram.", mute_speech=True
        )

    asyncio.run(run())
    assert events == [("search_vault", {"query": "thermal fixture", "note": "Bench Log.md"})]


def test_open_vault_note_by_title_and_advance_cursor(monkeypatch, tmp_path):
    import main

    for folder in ("Lab", "Archive"):
        (tmp_path / folder).mkdir()
        (tmp_path / folder / "Bench Log.md").write_text(
            "---\ntags: [fixture]\n---\n# Bench Log\nCheck the fixture.\nCheck the fixture.\nThen check the bolts.",
            encoding="utf-8",
        )
    monkeypatch.setattr(main, "get_vault_path", lambda: str(tmp_path))

    async def run():
        session = local_s2s_engine.local_engine.create_session("vault_reopen")
        assert "More than one" in await session.handle_text_prompt("Open the note Bench Log.", mute_speech=True)
        assert "Check the fixture" in await session.handle_text_prompt(
            "Open the note Lab/Bench Log.", mute_speech=True
        )
        assert "Check the fixture" in await session.handle_text_prompt("Read more from that note.", mute_speech=True)
        assert "check the bolts" in await session.handle_text_prompt("Read more from that note.", mute_speech=True)

    asyncio.run(run())


def test_revise_and_retire_memory_across_sessions(monkeypatch, tmp_path):
    memory = local_s2s_engine.unified_memory
    monkeypatch.setattr(memory, "DB_FILE", str(tmp_path / "memory.db"))
    monkeypatch.setattr(memory, "FACTS_FILE", str(tmp_path / "facts.json"))

    async def run():
        first = local_s2s_engine.local_engine.create_session("memory_original")
        await first.handle_text_prompt("Remember that the prototype color is blue.", mute_speech=True)
        assert "blue" in await first.handle_text_prompt("Recall the prototype color.", mute_speech=True)
        assert "asked me to remember" in await first.handle_text_prompt("Where did you get that?", mute_speech=True)
        assert "corrected" in await first.handle_text_prompt(
            "Correct that memory to the prototype color is green.", mute_speech=True
        )
        second = local_s2s_engine.local_engine.create_session("memory_updated")
        assert "green" in await second.handle_text_prompt("Recall the prototype color.", mute_speech=True)
        assert "retired" in await second.handle_text_prompt("Retire that memory.", mute_speech=True)
        assert "couldn't find" in await first.handle_text_prompt("Recall the prototype color.", mute_speech=True)

    asyncio.run(run())


def test_draft_preview_confirmation_and_undo(monkeypatch, tmp_path):
    import main

    monkeypatch.setattr(main, "get_vault_path", lambda: str(tmp_path))
    audit = []
    monkeypatch.setattr(main, "log_action", lambda *args: audit.append(args))
    events = []
    path = tmp_path / "Violett" / "Drafts" / "Bench Plan.md"

    async def run():
        session = local_s2s_engine.local_engine.create_session(
            "draft_test", on_tool=lambda tool, args: events.append((tool, args))
        )
        await session.handle_text_prompt("Draft a vault note titled Bench Plan with Test the fixture.", mute_speech=True)
        tool, action = events[-1]
        assert tool == "action_preview" and "Test the fixture." in action["content"]
        assert not path.exists()
        await session.resolve_action("wrong-id", True)
        assert not path.exists()
        await session.resolve_action(action["id"], False)
        assert not path.exists()
        await session.handle_text_prompt("Draft a vault note titled Bench Plan with Test the fixture.", mute_speech=True)
        await session.resolve_action(events[-1][1]["id"], True)
        assert "Test the fixture." in path.read_text()
        await session.handle_text_prompt("Undo the last draft.", mute_speech=True)
        assert path.exists()
        await session.resolve_action(events[-1][1]["id"], True)
        assert not path.exists()
        assert len(list((path.parent / "Retired").glob("*.md"))) == 1

    asyncio.run(run())
    assert [row[3] for row in audit] == ["declined", "success", "success"]


def test_action_history_reads_saved_draft_decisions(monkeypatch, tmp_path):
    import main

    log = tmp_path / "iris_actions.jsonl"
    monkeypatch.setattr(main, "ACTIONS_LOG_FILE", str(log))
    main.log_action("write_file", "sensitive", {"path": "Violett/Drafts/Bench Plan.md", "operation": "create"}, "success")
    main.log_action("write_file", "sensitive", {"path": "Unrelated.md"}, "success")
    main.log_action("write_file", "sensitive", {"path": "Violett/Drafts/Bench Plan.md", "operation": "undo"}, "declined")
    with log.open("a", encoding="utf-8") as incomplete:
        incomplete.write("{")
    events = []

    async def run():
        session = local_s2s_engine.local_engine.create_session(
            "action_history_test", on_tool=lambda tool, args: events.append((tool, args))
        )
        assert await session.handle_text_prompt("What did you do?", mute_speech=True) == (
            "The request to undo Bench Plan was canceled."
        )

    asyncio.run(run())
    assert events[0][0] == "action_history"
    assert [entry["outcome"] for entry in events[0][1]["actions"]] == ["declined", "success"]
    assert all(entry["timestamp"] and entry["path"].endswith("Bench Plan.md") for entry in events[0][1]["actions"])


def test_claude_interruptions_keep_one_answer(monkeypatch):
    async def evaluate(response, expected):
        monkeypatch.setattr(local_s2s_engine.router, "stream_claude", response)
        session = local_s2s_engine.local_engine.create_session("claude_interruption_eval")
        session.allow_claude = True
        assert await session.handle_text_prompt("Implement a parser.", mute_speech=True) == expected

    async def fails_before_text(*args, **kwargs):
        raise TimeoutError("synthetic timeout")
        yield ""

    async def fails_after_sentence(*args, **kwargs):
        yield "Define the input first. An unfinished"
        raise TimeoutError("synthetic timeout")

    def local_completion(*args, **kwargs):
        return iter([{"choices": [{"delta": {"content": "Local fallback."}}]}])

    monkeypatch.setattr(local_s2s_engine.router, "api_key", "unused-test-key")
    monkeypatch.setattr(local_s2s_engine.get_llama(), "create_chat_completion", local_completion)
    asyncio.run(evaluate(fails_before_text, "Local fallback."))
    asyncio.run(evaluate(fails_after_sentence, "Define the input first."))


def test_thinking_pause_keeps_both_fragments(monkeypatch):
    from types import SimpleNamespace

    async def run():
        session = local_s2s_engine.local_engine.create_session("thinking_pause_eval")
        fragments = iter(["I need a plan for.", "Testing the fixture.", "Stop talking."])
        monkeypatch.setattr(session, "whisper", SimpleNamespace(
            transcribe=lambda *args, **kwargs: ([
                SimpleNamespace(text=next(fragments), no_speech_prob=0.1)
            ], None)
        ))
        monkeypatch.setattr(session, "speaker_verifier", SimpleNamespace(is_enrolled=lambda: False))
        started = asyncio.Event()
        prompts = []

        async def reply(text, **kwargs):
            prompts.append(text)
            if len(prompts) == 1:
                started.set()
                await session._generation_stopped.wait()

        monkeypatch.setattr(session, "_execute_cognitive_turn", reply)
        pcm = bytes(6400)
        first = asyncio.create_task(session._process_user_turn(pcm))
        await asyncio.wait_for(started.wait(), timeout=2)
        session.handle_barge_in()
        session._capture_voice_continuation()
        await first
        await session._process_user_turn(pcm)
        assert prompts[-1] == "I need a plan for Testing the fixture."
        session._capture_voice_continuation()
        await session._process_user_turn(pcm)
        assert len(prompts) == 2
        assert session._recent_voice_turn is None

    asyncio.run(run())
