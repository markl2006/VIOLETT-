# Iris — Current State

Volatile companion to `ARCHITECTURE.md`. That file is the stable design
reference and build log; this one is "where we stopped." Update it at
the end of every working session. If the two ever disagree, the code
wins, then `ARCHITECTURE.md`, then this.

Last updated: 2026-08-03 (commit #70)

---

## Checking what's actually running

`python3 main.py --version`, or just start her — the commit is printed on
startup. If it disagrees with this file, trust the running code: this
note is written by hand and the stamp isn't.

## Resume block — paste this into a new chat

> Continuing work on Iris, my personal assistant project. Read
> `ARCHITECTURE.md` for the design and full build log, `STATE.md` for
> where we left off, `ROADMAP.md` for what's planned and why, and
> `FOR_CLAUDE.md` for real paths and machine facts you can't see from
> the code. Codebase is `main.py` (single file, 51 tools), tests in
> `test_main.py` (473). Don't re-derive the architecture — it's settled and
> documented. Tell me what you understand the current state to be before
> proposing anything, so I can catch drift.

---

## Where things stand

Commit #70 shipped: ElevenLabs as a second voice engine, opt-in via
`IRIS_TTS_ENGINE=elevenlabs` + two .env vars (API key, voice id).
Same SpeechEngine/chunker/queue as #69 — only the runner and a new
`_AudioFilePlayback` adapter are new. Spend tracked
(`iris_voice_usage.jsonl`, shown in `--usage`), not capped, matching
how conversation's own Claude spend is handled — `--voice` is
interactive-only so there's no unattended-spend risk to guard against.
Suite-verified only (473 passing); NOT yet run on the real Mac.

Commit #69 shipped: voice out. `--voice` speaks her replies aloud as
they stream — sentence-chunked, macOS `say` with auto-picked
Premium/Enhanced voice, engine swappable, confirmations still typed.
Suite-verified only (464 passing); NOT yet run on the real Mac, and
voice is precisely the feature where the sandbox can't hear the bugs.
Mark reprioritized 2026-08-03: voice ahead of app integrations. Next
voice commits: B (push-to-talk STT), C (barge-in + polish).

Commit #68 shipped. 442 tests passing, 51 tools. The self-evolution substrate is in: playbook (#64), self-development + proposals (#65), transcript learning + earned promotion (#66), the working model (#67). All suite-verified only — live verification is next, and the learn/think plists now exist as files and MUST be installed for any of it to self-sustain.

**Commits #58–#61 landed together** (explain_belief, record-time
contradiction check, goals, review_operations — see `ARCHITECTURE.md`),
built in a Claude chat sandbox against the real #57 file and verified
against the full suite there. **None of it has run on the real Mac
yet** — the standing convention says live testing is not optional, and
that's the immediate next step, not a formality: every feature batch so
far has surfaced something the sandbox couldn't.

**#58 also fixed a real bug shipped in #57:** `describe_completed`
contained pasted run_tool dispatch code, so `record_evidence` and
`revise_hypothesis` executed twice per use — every investigation's
evidence has been double-logged since the paste slipped in. Worth
checking `iris_investigation.json` and past closed investigations for
doubled entries before trusting their for/against counts.

**Working and verified on the real Mac:** everything through #23's
verification pass (conversation loop, streaming, routing, caching,
compaction, tiers, memory, transcripts, reflection, usage tracking,
`--check` with AppleScript and notifications). Later commits are
verified by the suite and spot-checked in real conversations up through
#57; #58–#61 are suite-verified only.

**Shipped but only judgeable through use:** the prompt additions from
#25, #54's character range, and now #58–#61's guidance (reach for
explain_belief, raise conflicts in the open, goal judgment, the
review_operations hard line). Anchors are pinned by tests; conduct isn't.

**launchd — three jobs, one loaded:**
- `com.mark.iris.check.plist`: loaded and exiting cleanly, BUT still the
  pre-#26 version — the `WorkingDirectory` fix has to be copied to
  `~/Library/LaunchAgents/` and the job unloaded/reloaded (`load` on a
  loaded job is a no-op). Until then the dedup-loss bug is live. See
  `FOR_CLAUDE.md` for exact commands.
- `com.mark.iris.learn.plist`: written in #37, never loaded. Run
  `--learn` by hand a few more times first, then install on a nightly
  `StartCalendarInterval` with the same `WorkingDirectory` key.
- `com.mark.iris.think.plist`: never loaded. Every ten minutes with the
  cheap gate; same install dance.

**Safe to delete:** `IRIS_LOGS/` — leftover from an older plist.
Pre-move failure logs only. See `FOR_CLAUDE.md`.

---

## Next up

**0a. Live-verify #70 (ElevenLabs) on the Mac** — the checklist:
- `.env` has `IRIS_ELEVENLABS_API_KEY` and `IRIS_ELEVENLABS_VOICE_ID`
  set (Mark picked a voice via TTS Arena / ElevenLabs directly).
- `python3 main.py --voice` with `IRIS_TTS_ENGINE=elevenlabs` set —
  startup should print "speaking via ElevenLabs", not the say fallback
  warning.
- Talk to her — confirm it's actually the picked voice, not Zoe.
- Temporarily break the API key (one wrong character) — confirm ONE
  visible `[voice] ElevenLabs request failed: HTTP 401` line prints,
  not silence and not a crash. Restore the key after.
- `python3 main.py --usage` after a real session — confirm a nonzero
  "ElevenLabs voice this month" line appears with a sane-looking
  estimate.
- Unset `IRIS_ELEVENLABS_VOICE_ID` only, leave the key — confirm the
  fallback-to-say warning names which variable is missing.

**0b. Live-verify #69 voice on the Mac** — the checklist:
- `say -v ?` — is a Premium/Enhanced voice installed? If not, download
  Zoe (Premium) first (System Settings → Accessibility → Spoken
  Content → Manage Voices) or the first test will use compact Samantha.
- `python3 main.py --voice` — startup should print the picked voice.
- Talk to her: does speech start on the first sentence, mid-generation?
- Ask for a script: the code block should be silent except "The code
  is on your screen."
- Trigger a sensitive action: she should finish speaking BEFORE the
  y/n appears, and the yes is typed.
- Quit mid-speech (Ctrl+C): does the `say` process die with the
  session, or keep talking? (Expected live-bug territory.)
- Ask her "can you speak?" — describe_self should say yes, and that
  she still can't hear.

**1. Live-verify #58–#61 on the Mac** — in progress: suite passed
(399 at the time), version confirmed, and the first hand test crashed
explain_belief on real pre-#53 log data — fixed as #62 with regression
tests. Re-run the suite (expect 403), then continue the hand tests:
ask her why she believes something (explain_belief), record a belief
that contradicts an old one, set and update a goal and open
`Iris/Goals.md` in Obsidian, run `--think` until the operations-review
mode comes up. Audit investigation history for the doubled-evidence
artifacts of the #57 bug.

**2. The plist install pass** — all three jobs above in one sitting,
then verify cycling via `iris_check.log` line count or
`launchctl print gui/$(id -u)/com.mark.iris.check`.

**3. Show Iris the four new commits and ask what she'd change.** She's
2-for-2 on catching design flaws in her own machinery (#49, #55); the
review costs one turn and #58–#61 were built without her.

**4. AI council — the last brain item, blocked on Mark.** Needs API keys
(Perplexity, OpenAI, Gemini — whichever). Mechanism can be scaffolded
key-free but can't be tested against anything real.

**Then integration and voice**, per `ROADMAP.md` Tier 2/3: calendar /
Spotify / Mail as real tools, then voice (streaming has waited for it
since #10), then transport → wake word → device profiles → arbitration →
handoff.

**Resolved, leave them:** token ceiling (16384, measured), learning
budget ($50/month learning-only, conversation uncapped).

**Standing rule from #44:** any capability added outside the tool list
needs a line in `describe_self()`. Applies to the plist installs above.

---

## Open questions

- Do goals earn their keep in real use, or do they duplicate what
  reminders + notes already covered? The wiring (session context,
  research sweep, nudges) is the bet; a month of use answers it.
- Does the record-time conflict check fire at a sane rate on real
  beliefs? The candidate filter's thresholds are guesses pending real
  data — too chatty and Mark starts skimming warnings, which is the
  #46 failure mode wearing a new coat.
- `review_operations`' failure detection is a stated heuristic (error
  prefixes in result text). If real failures slip past it, the fix is
  logging an explicit outcome for tool errors, not fattening the prefix
  list.
- The vault `Iris/` folder still hasn't been seen in Obsidian after
  real use (update_vault_note has likely still never run on the Mac).
  Goals.md now shares this question.
- Does `list_vault_notes` hold up against a few hundred real notes, or
  blow the output cap? 40-per-folder is a guess.
- `consolidate_memory` still hasn't run against real contradictory
  data — though #59 now catches new contradictions at write time, so
  the natural test case may take longer to appear.
- `LEARN_NOTES_PER_PASS` hardcoded at 8; env var if nightly passes run
  slow or thin.
- Does the action log stay readable in daily use? `--actions` caps at
  30; filtering by tier or outcome is the obvious next step.

---

## Standing conventions

- Comments, docstrings, and docs get updated in the same edit as the
  code they describe — never deferred to a cleanup pass. (The #61 batch
  tripped the version-match test on exactly this and was caught.)
- Regression tests go in immediately when a bug is fixed, built from
  the real data that exposed it where possible.
- Prompt-only changes get a structural test plus an explicit note that
  behavioral compliance is unverified.
- Live testing on the real Mac is not optional. Seven bugs so far
  (calendar timeout, comma delimiter, lookback margin, launchd path,
  describe_completed double-execution, legacy id-less log entries,
  compaction splitting a tool pair) were invisible to the sandbox — the
  sixth because real data predates the schema tests seed, the seventh
  because only a genuinely tool-dense session makes the bad boundary
  landing likely.
- Resolved items get deleted from this file, not stacked under newer
  ones — the moment it becomes a second build log it stops being useful.

---

## How to update this file

At the end of a session, revise the date, "Where things stand," "Next
up," and anything resolved under "Open questions." Keep it under two
pages — `ARCHITECTURE.md` already does the build-log job better.
