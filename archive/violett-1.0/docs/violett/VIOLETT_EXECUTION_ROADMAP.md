# Violett improvement roadmap

**Voices in our lives echo through time.** Violett is the voice-first successor to Iris. The RTX 5080 PC hosts her conversation, voice, memory, and tools. The phone, earbuds, and glasses are ways to reach the same assistant.

**Last updated November 17, 2026.** This is the working backlog. The [architecture blueprint](VIOLETT_ARCHITECTURE_BLUEPRINT.md) and [Iris roadmap](../iris/ROADMAP.md) preserve the original design and longer-term ideas. The [README](../../README.md) has setup and command examples.

## What works today

For the experimental development system, use the [Genesis specification](GENESIS_SPEC.md) and its [phased implementation plan](GENESIS_ROADMAP.md).

| Area | Current state | Remaining verification |
| --- | --- | --- |
| Local conversation | Qwen3 4B handles ordinary turns, with the bundled Llama model available as a fallback. Greetings, identity questions, pronunciation requests, and voice commands have direct routes. | Evaluate accuracy and latency across a wider set of real conversations. |
| Voice | Whisper → Qwen → Kokoro. Heart + Nicole is the dashboard voice with a **1.25× base pace and +2 semitone base pitch**. Includes contextual cadence, limited word emphasis, pronunciation overrides, silent stop, and recovery when a short thinking pause splits a sentence. | Broader listening tests with Mark's real mic, speakers, and earbuds. |
| Native speech | LFM3-Audio runs on the 5080 as a separate preview. | Compare conversation quality, voice control, memory integration, and first audible response time before choosing a production role. |
| Memory and sources | Explicit save and recall, source and date follow-ups, correction and retirement, and Obsidian search by title or phrase with excerpt follow-ups. | Improve retrieval and make provenance, revision history, and cross-session continuity easier to inspect. |
| Public web | Explicit search, automatic lookup for common current questions, public link reading, and clickable sources. | Evaluate source quality on changing facts and multi-source comparisons. |
| Tools and cloud assistance | Vault drafts support preview, approval, cancellation, and same-session undo. Optional Claude Haiku and Sonnet assistance uses Violett's identity and voice. Failure and interruption paths are tested. | Broaden the toolset and measure when each model is worth using. |
| Devices | Phone dashboard and G2 HUD routes exist. The G2 bridge has simulated gesture and audio coverage, and its private package was validated with a test origin. | Configure private phone access and test on the physical phone, earbuds, G2, and R1. |

The most recent recorded run of the Iris and local voice test suites passed **548 tests**. That count covers automated software checks. Physical device checks have their own acceptance criteria below.

## Next release priorities

1. **Test real conversation end to end.** Record representative turns with thinking pauses, quick follow-ups, background voices, and explicit stop commands. Check the transcript, answer, interruption behavior, and time to audible output.
2. **Make evidence and memory easy to inspect.** Show what was recalled, the source used, and what changed after a correction. Add relevant note retrieval without reviving the repeated-profile problem.
3. **Expand useful, reviewable actions.** Start with opening notes, reading agenda items, and managing local reminders. Keep previews, approvals, and action history consistent across devices.
4. **Complete physical device testing.** Bring up the private HTTPS hub, test phone and AirPods audio, then verify G2 text, microphone capture, and the R1 gesture.
5. **Measure before expanding cloud or native audio.** Use the same task and speech fixtures to compare local Qwen, Claude assistance, and native speech where each applies.

## Improvement backlog

### Conversation and voice

- [ ] Tune end-of-turn handling for unfinished thoughts. Compare simple silence timing with word, punctuation, and speech cues. Test multiple interrupted fragments and deliberate new turns.
- [ ] Measure first audible speech, output gaps, and stop-to-silence on real devices. Record warm and cold behavior separately.
- [ ] Improve speaker isolation and echo handling in shared rooms. Test quiet speech, keyboard noise, speaker bleed, and headset switching.
- [ ] Keep the current Heart + Nicole identity while improving connected phrasing, word emphasis, emotional delivery, and sentence endings one change at a time.
- [ ] Expand speech normalization for names, abbreviations, acronyms, numbers, units, equations, and mixed pronunciation such as “read.” Keep the written transcript intact.
- [ ] Review flagged speech examples with the exact utterance, correction, and voice settings. Turn accepted fixes into a pronunciation or cadence regression set.
- [ ] Evaluate native speech with the same conversations. Check whether a native model can preserve Violett's identity, voice, context, tools, stop behavior, and accuracy while improving latency.

### Knowledge, memory, and learning

- [ ] Rank vault matches by title, relevance, recency, and provenance. Add related-note suggestions and source-aware summaries across several notes.
- [ ] Show the cited note, excerpt, date, and revision history in the dashboard. Let Mark ask why a fact was selected or identify an outdated source.
- [ ] Handle aliases, conflicting claims, and corrections to older copies. Test that retired wording stays out of recall after restart and across devices.
- [ ] Resume explicitly selected discussions and open tasks across sessions. Keep general questions free of unrelated personal memory.
- [ ] Unify structured facts, saved decisions, project state, and user-approved preferences across local and Claude-assisted turns.
- [ ] Build a review queue for inferred preferences and a short weekly recap of proposed changes. Promote only reviewed items to durable memory.
- [ ] Add memory export, backup and recovery, and a clear distinction between retiring a claim and deleting it.

### Models, routing, and evaluation

- [ ] Create a repeatable task set for basic facts, ambiguous requests, research, planning, code, and tool use. Track correctness, grounding, latency, and cloud cost.
- [ ] Route by required capability, context size, expected difficulty, and stakes. Test short hard prompts and long easy ones.
- [ ] Test when Qwen can solve a task locally and when Haiku or Sonnet improves the result. Keep Claude assistance optional and send only the context needed for that task.
- [ ] Support user overrides such as “keep this local” and requests for a deeper pass. Record the routing reason and make it explainable.
- [ ] Test unavailable providers, partial outputs, token limits, and interruptions. Keep completed answers and speculative fragments separate.
- [ ] Evaluate a stronger local model only against the 5080's real VRAM headroom, voice responsiveness, and accuracy baseline.

### Tools, approvals, and accountability

- [ ] Add scoped read-only tools for vault and file lookup, calendar, reminders, and connected apps. Prefer official APIs where available.
- [ ] Add reversible actions such as local reminders, note edits with a diff, and draft scheduling. Persist action history and make undo available across sessions.
- [ ] Extend approval previews and action records to sensitive writes, terminal actions, and changes in external apps. Require explicit approval to send messages or emails.
- [x] Add an activity view for draft creation and undo decisions. “What did you do?” reads the latest recorded draft decision.
- [ ] Extend the activity view to other tools and show the actual result, affected item, and approval record.
- [ ] Bring forward Iris's vision and screenshot capabilities when needed, with a clear preview of what would be captured or shared.
- [ ] Keep proposed code changes in an isolated workspace for review. Run tests and show the diff before changing the running hub.

### Phone, earbuds, glasses, and other surfaces

- [ ] Configure private HTTPS access to the PC. Verify the phone can connect, authorize its microphone, and reconnect after sleep or a network change.
- [ ] Test AirPods microphone and playback routing, audio quality, interruptions, and fallback when the earbuds disconnect.
- [ ] Build the G2 package with the actual private hub address and test it in Even Hub. Verify display pagination, microphone capture, R1 input, and recovery after disconnect.
- [ ] Define output preferences for the workstation, headphones, phone, glasses, and Watch. Test a silent HUD or haptic reply in meetings and clear mic and playback indicators.
- [ ] Test handing an active task from desktop to phone, and decide which device should answer when several hear the same request.
- [ ] Explore push-to-talk, wake word or phone shortcut, and background session support. Compare WebRTC only if browser audio and the existing connection prove limiting.

### Installation, reliability, and maintenance

- [ ] Consolidate Windows setup, dependency versions, model downloads, and hardware checks into a repeatable installation. Document the regular hub and preview ports.
- [ ] Add a health view for the local model, memory store, audio path, and optional cloud or device dependencies.
- [ ] Plan controlled restarts and updates so an active conversation can finish first. Verify graceful shutdown, session recovery, and rollback.
- [ ] Test memory and config backups, restore drills, and permissions after a reinstall. Keep API keys, model files, personal transcripts, and audio feedback out of source control.
- [ ] Add a repeatable release check for desktop conversation, memory correction, tool approval, and device connectivity. Track actual test results instead of an overall percent complete.

### Later exploration

- [ ] Try opt-in briefings or proactive reminders after the source, approval, and delivery rules are reliable. Test quiet hours and how to dismiss or mute them.
- [ ] Explore camera or environmental context and a ROS 2 or Micro-ROS robotics prototype. Start with observation or simulation and define what would require approval before any physical actuation.

## What should stay consistent

Violett is one identity across models and devices. The core conversation works locally with no API charges once its models are installed. Paid assistance is opt-in. Mark can stop audio immediately, inspect the source of a claim, and decide what gets saved or acted on. The purpose of collecting feedback is to make targeted, reviewable improvements to the assistant.
