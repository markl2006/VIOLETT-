"""Exercise the text sent to inference using an isolated dashboard and fictional dialogue."""

import asyncio

import pytest

from test_conversation_continuity import hub
from memory import unified_memory
from violett import reply_policy


@pytest.mark.parametrize(("question", "intent"), [
    ("Can you see what's on my screen right now? Which window is open?", "now"),
    ("How could we build a screen-sharing feature for Violett on Windows?", "design"),
    ("Write a one-paragraph prompt I can paste into Codex to add screen sharing.", "handoff"),
    ("Suggest a name for a fictional violet bakery.", "unrelated"),
])
def test_hub_sends_the_actual_request_and_capabilities_to_inference(hub, question, intent):
    async def run():
        session = hub.engine.create_session("fictional-capabilities")
        reply = await session.handle_text_prompt(question, mute_speech=True)
        assert reply == hub.model.reply
        assert len(hub.model.calls) == 1
        system, user = hub.model.calls[0]
        assert user == {"role": "user", "content": question}
        assert system["role"] == "system"
        inventory = reply_policy.hub_capabilities(web=False, session_memory=False, dashboard_actions=False)
        assert inventory in system["content"]
        guidance = system["content"].replace(inventory, "", 1).lower()
        assert ("zero screen frames" in guidance) == (intent == "now")
        assert ("local vision model" in guidance) == (intent in {"design", "handoff"})
        assert ("imperative" in guidance) == (intent == "handoff")

    asyncio.run(run())


def test_previous_assistant_refusal_stays_historical_not_a_current_capability(hub):
    earlier = "Screen viewing goes against my core design and safety rules."
    unified_memory.checkpoint_conversation_exchange(
        "fictional-older", 0, "Can you see the screen of my computer?", earlier,
    )
    async def run():
        session = hub.engine.create_session("fictional-followup", personal_history=True, on_tool=lambda *_: None)
        question = "In our previous conversation you said screen access violated your safety rules. Is that really why? Can we develop it together?"
        correction = await session.handle_text_prompt(question, mute_speech=True)
        assert not hub.model.calls
        assert "window" in correction.lower() and "vision" in correction.lower()
        followup = "Turn that into a one-paragraph prompt I can paste into Codex."
        await session.handle_text_prompt(followup, mute_speech=True)
        messages = hub.model.calls[-1]
        inventory = reply_policy.hub_capabilities(web=False, session_memory=True, dashboard_actions=True)
        assert inventory in messages[0]["content"]
        assert messages[-3:] == [{"role": "user", "content": question},
                                 {"role": "assistant", "content": correction},
                                 {"role": "user", "content": followup}]
        assert earlier not in str(messages)
        raw = unified_memory.conversation_archive_context("screen", "fictional-followup")
        assert any(row["assistant"] == earlier for row in raw)

        # A request for the historical wording still gets the actual quotation.
        untouched = hub.engine.create_session("fictional-verbatim", personal_history=True)
        await untouched.handle_text_prompt(
            "In our previous conversation about my screen, quote exactly what you said about your core design and safety rules.",
            mute_speech=True,
        )
        assert any(m["role"] == "assistant" and earlier in m["content"] for m in hub.model.calls[-1][1:-1])

    asyncio.run(run())


def test_user_clarification_after_repeated_screen_refusals_keeps_design_context(hub):
    async def run():
        session = hub.engine.create_session("fictional-screen-design")
        history = [
            {"role": "user", "content": "Can you see my screen?"},
            {"role": "assistant", "content": "I can’t see your screen or access external tools like Codex. That’s not possible within my design or safety rules."},
            {"role": "user", "content": "Yeah, I'm still building you and I want to figure out how to make you see my screen"},
            {"role": "assistant", "content": "That goes against my core design and safety rules. I can’t bypass those limits."},
        ]
        session._history.extend(history)
        request = "Okay, I'm here to tell you that it is possible with your design and safety rules and I want to figure out how to do it."
        correction = await session.handle_text_prompt(request, mute_speech=True)
        assert not hub.model.calls
        assert "window" in correction.lower() and "vision" in correction.lower()
        assert session._history[:4] == history

        await session.handle_text_prompt("Give me a Codex prompt.", mute_speech=True)
        messages = hub.model.calls[-1]
        instructions = messages[0]["content"].lower()
        assert "imperative" in instructions and "local vision model" in instructions
        assert not any(turn["content"] in str(messages) for turn in history if turn["role"] == "assistant")
        assert session._history[:4] == history

        await session.handle_text_prompt("Write a Codex prompt to test the CSV reader.", mute_speech=True)
        assert "local vision model" not in hub.model.calls[-1][0]["content"].lower()

    asyncio.run(run())


def test_capabilities_match_enabled_features_and_are_optional_outside_the_hub():
    settings = dict(web=False, session_memory=False, dashboard_actions=False)
    disabled = reply_policy.hub_capabilities(**settings)
    assert "no screen images" in disabled.lower()
    assert "prompts" in disabled.lower() and "codex" in disabled.lower()
    assert "typed text" in disabled.lower() and "speech transcripts" in disabled.lower()
    for feature in settings:
        enabled = reply_policy.hub_capabilities(**{**settings, feature: True})
        assert enabled != disabled, feature
    original = reply_policy.conversation_prompt("fictional expansion")
    assert disabled not in original
    grounded = reply_policy.conversation_prompt("fictional expansion", ["verify"], capabilities=disabled)
    assert disabled in grounded
    assert reply_policy.RULES["verify"] in grounded


@pytest.mark.parametrize("question", ["Give me a Codex prompt.", "Give me a Codex prompt. Include that test word."])
def test_handoff_after_a_bad_answer_keeps_unrelated_facts_in_same_reply(hub, question):
    async def run():
        session = hub.engine.create_session("fictional-side-detail")
        stale = "Seeing your screen goes against my safety rules."
        detail = "Use VIOLET-FERN as the visible test word."
        session._history.extend([
            {"role": "user", "content": "How can we build screen sharing? What word should we use to test it?"},
            {"role": "assistant", "content": stale + " " + detail},
        ])
        await session.handle_text_prompt(question, mute_speech=True)
        assert len(hub.model.calls) == 1
        messages = hub.model.calls[0]
        assert "local vision model" in messages[0]["content"].lower()
        assert stale not in messages[2]["content"] and detail in messages[2]["content"]
        assert session._history[1]["content"] == stale + " " + detail

    asyncio.run(run())


def test_offering_to_prompt_codex_carries_the_window_integration_forward(hub):
    async def run():
        session = hub.engine.create_session("fictional-implicit-handoff")
        history = [
            {"role": "user", "content": "I want to build you the ability to see my screen."},
            {"role": "assistant", "content": "I can’t see your screen, and I don’t have the ability to access or build that feature. "
                                             "Let me know what you’d like to work on instead."},
        ]
        session._history.extend(history)
        request = "Oh, I mean, I have Codex with me and I think that we could prompt him to help you get that ability."
        await session.handle_text_prompt(request, mute_speech=True)
        messages = hub.model.calls[-1]
        system = messages[0]["content"].lower()
        assert "paste-ready implementation prompt addressed to codex" in system
        assert "local vision model" in system
        assert "what would unblock it" in system
        assert "work on instead" not in str(messages)
        assert messages[-1] == {"role": "user", "content": request}
        assert session._history[:2] == history

        await session.handle_text_prompt("We could ask Codex to write a CSV import test.", mute_speech=True)
        assert "local vision model" not in hub.model.calls[-1][0]["content"].lower()

    asyncio.run(run())
