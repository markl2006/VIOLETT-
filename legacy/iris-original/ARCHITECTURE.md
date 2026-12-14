# Iris — Architecture Reference

This is the single source of truth for how Iris is designed. If you're a
future Claude session (or Mark, six months from now) picking this back up:
read this before making design decisions, and update it when a real one
gets made — don't let decisions live only in chat history.

## Vision, in one line

A Jarvis-style personal assistant: Claude's API as the brain, voice-first,
running persistently across Mark's devices (Mac, iPhone, iPad — Watch and
Windows possibly later), with real ability to act, not just talk.

## Core mental model: one brain, many mouths

Don't build a separate assistant per device. Build **one backend** (brain +
hands) and **thin voice clients** on each device that just capture audio,
send text, and speak the reply. "Feels like it's everywhere" comes from
every device reading the same shared state — not from copies of Iris
running independently.

## The four layers

1. **Voice I/O** (per device) — wake word detection, speech-to-text in,
   text-to-speech out.
2. **Brain** (one shared backend) — the orchestration loop: calls Claude's
   API, holds conversation state, decides which tool (if any) to call.
3. **Hands** — two kinds, in priority order:
   - Structured tools with a real API (calendar, Spotify, files) — fast,
     reliable, defined explicitly.
   - Computer use (screenshot → click/type → repeat) as the generalist
     fallback for anything without a dedicated tool.
4. **Session/state store** — shared memory and "what we're in the middle
   of," so any device can pick up an in-progress task.

## Wake word: two-tier design

- **Always-on listener** (e.g. Porcupine, openWakeWord, Vosk) — tiny,
  cheap, does nothing but pattern-match one trigger phrase ("Hey Iris").
- **Heavy brain path** only wakes up once the trigger fires. This is what
  lets "standby" not mean a full assistant idling in memory.

## Multi-device reality check

Apple's sandboxing is a hard constraint, not a bug in the design:

| Device | Wake mechanism | Why |
|---|---|---|
| Mac | Real custom wake word, always-on background process | Full mic + Accessibility API access, no sandbox restriction |
| Windows | Real custom wake word, background service | Same freedom as Mac |
| iPhone / iPad | Ride on Siri via Shortcuts / App Intents | Apple blocks 3rd-party always-on background listening |
| Watch | Trigger-only (raise-to-speak, Shortcuts complication) | Most locked down of all |

Practical read: **Mac is where Iris has real hands.** iPhone/iPad/Watch are
capable voice front-ends limited to whatever Apple exposes (Reminders,
Calendar, Shortcuts, HomeKit) — a much smarter Siri, not a second Jarvis.

## Arbitration (multiple devices hearing the wake word at once)

Each device that hears the trigger sends a small signal (confidence,
timestamp) to a coordinator. Coordinator picks a winner, tells the rest to
stand down. Same problem Amazon solved for multi-Echo rooms, smaller scale.
**Not needed for MVP** — only matters once more than one device is awake
and listening simultaneously.

## Handoff / continuity

Not a literal device-to-device transfer. Every device reads/writes the same
backend session state — "handoff" just means device B asks the backend for
current state and continues. Start with **explicit** handoff ("continue
this on my phone"). Implicit/proximity-based handoff is a stretch goal, not
a starting point.

## Capability routing: intent → lookup → dispatch

The brain's job is never "know how to click through Spotify's UI." It's:
1. Parse the intent (what, which app/service, which entities).
2. Look up whether something can do it.
3. Dispatch a structured command to whichever executor handles it.

**Prefer a real API over automation whenever one exists** (Spotify Web API,
Canvas API, Calendar API) — faster and doesn't break when a UI changes.
Fall back to OS-level automation only when there's no API:
AppleScript/Shortcuts (Mac), PowerShell/AutoHotkey (Windows), Shortcuts +
URL schemes (iOS/iPadOS), Shortcuts complications (Watch).

**Device profile**: a small per-device config of defaults — default
browser, default music app, which integrations are API-backed vs.
Shortcuts-fallback, what this device is even capable of. This is what lets
"search this up" resolve to the right app without specifying it every time.

## Permission tiers

| Tier | Examples | Behavior |
|---|---|---|
| Read-only | check calendar, read a file, search web | Runs immediately |
| Reversible | open an app, set a reminder | Runs immediately, reports after |
| Sensitive/irreversible | send a message, delete, buy, change a setting | Describes the action, waits for a yes |

Keep the tier mapping in config, not scattered through code. Log every
action regardless of tier.

## Build log — what's actually working right now

- **Commit #1**: terminal chat loop, Claude API, conversation memory
  persisted across turns. Tested and confirmed working.
- **Commit #2**: first real tool (`get_current_time`), full
  tool_use → execute → tool_result loop. Tested and confirmed working.
- **Commit #3**: permission tiers. Every tool has a risk tier
  (`read_only` or `sensitive`, defaulting to `sensitive` if unlisted).
  Read-only tools (`get_current_time`, `read_file`) run instantly.
  Sensitive tools (`write_file`) describe the pending action in plain
  language and wait for a yes/no before running. Declines are reported
  back to Claude as a tool result so she can acknowledge them naturally
  instead of retrying. Tested and confirmed working.
- **Commit #4**: general execution. Added `run_command` (sensitive tier)
  — runs a real shell command and returns stdout/stderr. This is the
  answer to "does every task need its own pre-built tool?": no. Instead
  of a fixed function per possible task, Iris has one general capability
  and writes the specific command for whatever's asked, in the moment.
  `main.py` itself never changes — only what she does *with* this fixed
  tool varies. Confirmation shows the literal command, not a paraphrase,
  so the user is approving something they can actually read. Tested and
  confirmed working.
- **Commit #5**: transparency. Iris's narration text now prints live —
  any explanation she gives alongside a tool call shows up before the
  confirmation prompt, not just her final answer. `run_command` streams
  output line-by-line as it happens instead of only reporting a summary
  afterward. Its confirmation is explicitly framed as her asking to take
  control of the terminal. Also fixed a real bug caught by testing: the
  original timeout only killed the outer shell process, not commands
  running inside it (e.g. `sleep`), so a hung command wouldn't actually
  stop. Fixed by running commands in their own process group and killing
  the whole group on timeout (`os.setsid` / `os.killpg` — Unix-only,
  fine since Iris's hands live on macOS). Explicit operating rules are
  now documented at the top of `main.py` itself, not just here. Tested
  and confirmed working, including the timeout fix.
- **Commit #6**: memory, in three deliberately separate layers —
  - `search_vault` (read-only tier): searches Mark's Obsidian vault on
    demand via `IRIS_VAULT_PATH`. Not preloaded into context — queried
    like any other tool, only when relevant. Skips `.obsidian` and other
    hidden folders. Matches on filename or content, returns up to 10
    results with a snippet each.
  - `remember_fact` (reversible tier — the first tool to actually use
    this tier): appends a short fact to `iris_memory.md`. This is the
    tier working as originally designed: runs immediately, no
    permission needed, but prints a visible note afterward so nothing
    accumulates invisibly.
  - Session transcripts: every conversation is saved to `iris_sessions/`
    as a plain-text `.md` file when the session ends (via a `finally`
    block, so it saves even after an error or Ctrl+C). NOT reloaded into
    future sessions automatically — that's what `iris_memory.md` is for.
    Transcripts exist so nothing is lost and a future summarization step
    has real data to work from.

  `build_system_prompt()` reads `iris_memory.md` fresh on every API call
  (not cached at startup) and appends it to the base system prompt, so a
  fact remembered mid-session is available to her immediately, same
  session. Tested and confirmed working, including vault edge cases
  (missing config, bad path, hidden folders, no matches).

## Memory design rationale

Three tiers of memory exist on purpose, not by accident — each solves a
different problem, and conflating them causes real issues:

- **Vault** = ground truth about Mark's life, already maintained by him,
  queried on demand. Large and detailed — never preloaded in full.
- **Durable memory** = small, curated, always loaded. This is what makes
  Iris actually improve over time: not more raw data, but better
  distilled facts she's chosen to keep.
- **Session logs** = complete history, kept but not reloaded. Protects
  against data loss without bloating every future prompt with everything
  ever said.

Not yet built: automatic summarization (pulling durable facts out of a
session log without Mark or Iris explicitly deciding to remember them
mid-conversation) and any pruning/summarization of `iris_memory.md` once
it grows large. Both are reasonable next steps once the manual version
proves useful — deliberately not built yet to keep this commit testable
and its behavior fully predictable.

## Efficiency: caching and compaction (commit #7)

Two separate mechanisms, both invisible day-to-day:

- **Prompt caching**: `cache_control={"type": "ephemeral"}` passed as a
  top-level field on every call to `client.messages.create()`. This is
  Anthropic's "automatic" caching mode — it reuses the unchanged prefix
  (system prompt, tools, growing history) across calls instead of
  reprocessing it every turn, which is real cost and latency savings for
  something used repeatedly all day. Confirmed the SDK/API accept the
  parameter (request reaches the server correctly). Set `IRIS_DEBUG=1`
  before running to print cache read/write token counts after each
  response and see it working directly.
- **Conversation compaction**: once `conversation` exceeds
  `CONVERSATION_TRIGGER` (20 messages), everything except the last
  `KEEP_RECENT` (10) gets summarized by a separate lightweight API call
  and replaced with a compact recap, injected into the system prompt via
  `build_system_prompt(session_summary)` — same pattern as durable
  memory, just session-scoped instead of persisted to disk. This can
  only safely trigger *between* full turns, never mid-tool-loop, since a
  dangling `tool_use` block with no matching `tool_result` breaks the
  next API call — `compact_conversation_if_needed()` is only ever called
  in `main()` right after `ask_iris()` returns, which is guaranteed to be
  a clean boundary. If the summarization call itself fails, compaction
  is skipped for that turn rather than losing anything — it just tries
  again once more turns accumulate.

Tested: text extraction across all three real message shapes (plain
string, dict-based tool results, SDK-object-based assistant content),
the summarizer call with a mocked client, trigger/no-trigger boundary
behavior, that recent turns survive untouched, that the summary reaches
the system prompt, and that a failed summarization call doesn't crash or
lose data. Full regression pass across every tool from commits #1–#6
confirmed nothing broke in the rewrite.

## Model routing (commit #8)

Not every message needs the same amount of reasoning. Before each user
message is handled, a fast classification call (Haiku) reads just that
message and returns one word — `fast`, `standard`, or `deep` — which
selects the model for that turn:

| Complexity | Model | Use |
|---|---|---|
| fast | Haiku 4.5 | simple lookups, quick tool actions, casual chat |
| standard | Sonnet 5 | typical requests (the default so far) |
| deep | Opus 4.8 | complex, multi-step, or high-stakes reasoning |

`classify_complexity()` fails safe to `standard` on any error or
unexpected response — a misrouted message costs a little efficiency,
never correctness. Verified against both a mocked client and a real
failing API call (bad key), not just simulated failures. Conversation
compaction's summarization call also now uses the fast model, since
compressing text doesn't need deep reasoning. The chosen model is fixed
for the whole turn (including any tool loop within it) rather than
re-classified per tool call, for consistency. Routing is silent by
default; `IRIS_DEBUG=1` prints which complexity/model was chosen per
message, same convention as the cache stats from commit #7.

Tradeoff, stated plainly: this adds one extra fast API call before every
message. Worth it for a personal assistant used constantly through the
day — cheap/fast on easy stuff, strong where it matters — but it is not
free, and worth knowing if latency on trivial messages ever feels off.

Not yet built: a way for Iris to self-escalate mid-conversation (e.g. an
`escalate_to_opus` tool she calls herself if a "standard" turn turns out
harder than the initial classification guessed). Left out of this commit
to keep routing behavior simple and fully predictable — one clean
decision per turn, made once, up front.

## Commit #9: compaction testability

`CONVERSATION_TRIGGER` and `KEEP_RECENT` became configurable via
`IRIS_COMPACTION_TRIGGER` / `IRIS_COMPACTION_KEEP` (defaults unchanged:
20/10), so compaction can be forced to fire quickly in a short test
session instead of requiring ~20 real messages. Added a debug line
(`[debug] compaction triggered: ...`) so it's directly visible rather
than inferred. Also added a safety guard: if `KEEP_RECENT` is configured
at or above the trigger length (e.g. by mistake while testing), the
function clamps `keep` so there's always at least one message left to
actually summarize, rather than silently doing nothing or erroring.
Verified via a live test session (see conversation) — routing, caching,
compaction, and permission tiers all confirmed working together in one
sitting using lowered thresholds. One real finding from that session
worth noting: prompt caching does not carry across different models — a
cache built for Sonnet is useless to Opus, so switching models mid-session
means each model rebuilds its own cache from scratch on first use. Not a
bug, just how the two features interact.

## Commit #10: streaming responses

`ask_iris()` now uses `client.messages.stream()` instead of
`client.messages.create()`. Text prints as it's generated — via
`stream.text_stream`, which yields only text deltas and skips tool-input
JSON deltas — instead of waiting for the complete response before
printing anything. `stream.get_final_message()` afterward returns the
identical `Message` object `.create()` would have returned, so none of
the downstream logic (tool dispatch, tiers, session logging, cache
stats) needed to change — only how the response is obtained and
displayed. This was motivated directly by testing: Opus responses were
visibly a long silent wait followed by a wall of text, which is a bad
experience even in text and would be a non-starter for voice, where
speech synthesis needs to start on the first sentence while the rest is
still generating rather than waiting for the whole answer. Streaming is
foundational for that — built now, ahead of voice, deliberately.

Verified: `cache_control` works identically on `.stream()` as it did on
`.create()` (confirmed against a real, if unauthenticated, API request —
not just a local check). Tested the full display logic with a mocked
stream (chunks assemble correctly, `session_log`/`conversation` update
identically to the old non-streaming version) and the full tool-use loop
across two consecutive streamed calls (narration streams, tool executes,
final answer streams). Full regression pass across every other feature
confirmed nothing broke in the conversion.

## Commit #11: plain conversational response style

Reframed from "voice mode" to something simpler: the current interface
(a terminal) never rendered markdown to begin with, so `##` and `**`
showing up in responses was never actually serving a purpose — just
literal stray characters. Rather than building a separate voice-mode
flag, `BASE_SYSTEM_PROMPT` now just always asks for plain conversational
writing: no markdown formatting of any kind, and multiple points said as
natural sentences instead of a bulleted list. Also addressed the
"exhaustive essay by default" pattern observed in the monorepo/multi-repo
test — she's now asked to lead with a short, direct take and offer to go
deeper, rather than front-loading full structured analysis on every
open-ended question. This benefits the terminal today and voice later,
with no separate mode needed for either.

This is prompt-only — no new tool, no code logic change — so there's
nothing to unit test beyond confirming the prompt renders correctly
(verified) and that no regression occurred elsewhere (verified). Actual
compliance (does she really stop using markdown, does she really lead
with a short take) can only be judged by using her, not by an automated
test — flagged here as the one commit in this log that's verified
structurally but not behaviorally, pending real usage.

## Commit #12: bounded self-correction and clarifying questions

Two more additions to `BASE_SYSTEM_PROMPT`, the last two items from the
original "brain improvements" brainstorm besides proactivity:

- **Self-correction**: on a tool failure, she's now asked to look at the
  actual error and try one obviously-corrected approach before reporting
  failure and stopping, rather than reporting the first error and just
  waiting. Deliberately *not* enforced with a hard retry counter in
  code — `run_command` and `write_file` are both `sensitive` tier, which
  means every attempt, corrected or not, already requires its own
  separate yes from the user. That existing permission gate *is* the
  bound; no runaway-retry risk to guard against in code. Verified this
  mechanically: a failing command followed by a corrected one, each
  independently requiring confirmation.
- **Clarifying questions**: she's asked to ask before acting on a
  genuinely ambiguous request that would change what she actually does
  — but explicitly told not to ask about things she can reasonably infer
  or that don't change the outcome, to avoid the opposite failure mode
  (asking about everything, which is its own kind of annoying).

Both prompt-only, same shape as commit #11 — no new tools, no new
control flow. Verified the prompt renders with both instructions intact,
full regression pass across every other feature, and full smoke test.
Actual behavioral compliance (does she really self-correct once and
stop, does she really ask only when it matters) is, like commit #11,
only checkable through real use, not an automated test — flagged here
the same way.

## Commit #13: memory consolidation

Two new tools, deliberately split by risk level rather than one combined
action:

- **`consolidate_memory`** (read-only): sends the current
  `iris_memory.md` to Claude (Sonnet — this needs real judgment about
  what's duplicated or superseded, more than a fast classification task)
  with instructions to identify duplicate, contradicted, or stale facts
  and propose a cleaned-up version. Touches nothing on disk — purely a
  preview. Short-circuits with no API call at all if memory is empty.
- **`apply_memory_consolidation`** (sensitive): the only tool that
  actually writes the new version — and only after `describe_action`
  shows the real proposed content in the confirmation prompt (same
  pattern as `write_file`), so the user is approving something they can
  actually read, not trusting a summary. Before writing, it backs up the
  current memory file to `iris_memory_backups/<timestamp>.md` — nothing
  is ever silently lost during cleanup, consistent with rule #6.

The two-step split matters: the system prompt explicitly forbids
chaining `apply_memory_consolidation` right after `consolidate_memory`
without showing the user what would change in between — consolidation
touches what she'll believe about Mark going forward, which is exactly
the kind of action that needs a human in the loop, not just any tool
output.

One structural change this required: `run_tool()` now takes an optional
`client` parameter, since `consolidate_memory` is the first tool that
needs to make its own API call rather than just touching the filesystem
or shell. All three call sites in `ask_iris()` updated to pass it
through.

Tested: empty-memory short-circuit (no wasted API call), a full
propose → verify-correctness → apply → verify-backup cycle with a
mocked client (confirmed the proposal correctly dropped a superseded
fact while the backup preserved it), tier correctness, the confirmation
preview showing real proposed content, and that `run_tool` correctly
threads the client through. Full regression pass across all 8 tools and
full end-to-end smoke test.

## Commit #14: capping tool output size

`read_file` and `run_command` had no limit on how much content entered
the conversation — read one large file, and its entire contents sat in
context (and got billed on) for the rest of the session, and eventually
made compaction summarize through it too. Added a shared `cap_output()`
helper (default 4000 chars, configurable via `IRIS_MAX_TOOL_OUTPUT`):
text under the limit passes through unchanged, text over it gets
truncated with a clear note on how much was cut and an invitation to ask
for a narrower slice if needed.

The one subtlety that mattered here: `run_command`'s live terminal
display (built for commit #5, so the user watches output happen in real
time) had to stay completely uncapped — only the *returned* value, the
thing that actually enters the conversation and costs tokens, gets
capped. Verified this distinction directly: a 10,000-character command
output showed all 10,000 characters live in the terminal while the
returned value was capped to ~4000. `search_vault` was already
self-limiting by result count rather than character count and didn't
need this change.

Tested: short text passes through unchanged, long text truncated with
the correct remaining-character count, small files/commands unaffected,
large files/commands capped correctly, the live-vs-returned distinction
for `run_command` confirmed directly, and the env var override works.
Full regression pass across all 8 tools and full end-to-end smoke test.

## Commit #15: usage tracking

Every real API call (the main conversation, classification, compaction
summarization, and memory consolidation) now logs to `iris_usage.jsonl`
— one line per call, model + token counts, persisted across sessions,
not just the current one. Logging never raises; a failure to write the
log should never interrupt an actual conversation.

A new `python3 main.py --usage` mode reads the log, aggregates by model,
and prints an estimated cost using pricing constants baked into the
script (Haiku 4.5 $1/$5, Sonnet 5 $2/$10, Opus 4.8 $5/$25 per million
tokens, confirmed current as of Aug 2, 2026; cache reads at 10% of input,
cache writes at ~1.25x for the 5-minute "ephemeral" cache this script
uses). Deliberately reads only a local file — no API call, no key
required — so checking spend never itself costs anything. Explicitly
labeled as a rough estimate with a pointer to the real bill at
console.anthropic.com, and flags that Sonnet 5's pricing changes after
Aug 31, 2026, which will need a constant update here or estimates will
run low from that date on.

Tested: correct JSON-line logging, safe no-op on missing usage data,
the empty-log message, cost math hand-verified against a known
input/output/cache-write combination, correct summing across repeated
calls to the same model, and — the one that actually mattered here —
confirmed `--usage` works with zero `ANTHROPIC_API_KEY` set at all.
Full regression pass across all 8 tools and full end-to-end smoke test.

## Commit #16: quality-of-life batch

Three small, deliberately unexciting fixes — done because the project
had gotten substantial, not because any unlocked new behavior:

- **`write_file` backup-before-overwrite**: same principle as memory
  consolidation (commit #13), now applied consistently. Backs up to
  `iris_file_backups/<timestamp>_<filename>` before overwriting an
  existing file. Best-effort — a binary or unreadable old file logs
  nothing and doesn't block the write itself, since backing up a file
  should never be the reason a write fails.
- **`.env` config file** (`load_env_file()`): consolidates the growing
  list of `export` lines into one file. Real subtlety: several settings
  (`CONVERSATION_TRIGGER`, `MAX_TOOL_OUTPUT_CHARS`, etc.) are read from
  `os.environ` at *module import time*, not inside `main()` — so the
  loader has to run at the very top of the file, before those constants
  are defined, or the config file would be silently too late to affect
  them. Verified this exact timing directly. An explicit shell `export`
  always still wins over the file.
- **`test_main.py`**: a real, runnable pytest suite (45 tests, all
  passing) consolidating the ad-hoc verification done for every commit
  up to this point. Run anytime with `pytest test_main.py -v`, no API
  key required — everything that calls the API is mocked.

## Commit #17: session-end reflection

`reflect_on_session()` reviews the session transcript at exit and looks
for durable facts that came up naturally but were never explicitly
saved via `remember_fact` mid-conversation — genuinely new context, not
a restatement of what's already in memory. Capped at 3 candidates.
`offer_session_reflection()` presents them and lets the user pick which
(if any) actually get remembered — same explicit/visible principle as
every other memory write in Iris; nothing is ever saved without this
step.

Wired into `main()` carefully: only offered on a graceful `quit`, never
on Ctrl+C (someone hitting Ctrl+C clearly wants out immediately, not one
more prompt), and only if the session has at least a couple of real
exchanges — no point spending an API call reflecting on "what time is
it, quit." Wrapped in its own try/except so a reflection failure can
never block a clean exit.

Tested: `NONE` response yields no candidates, real candidates parse and
cap at 3, empty session log skips the API call entirely, API failure
returns an empty list rather than raising, selective approval only
saves the chosen facts, full decline saves nothing, and — the case that
mattered most — zero candidates means zero prompts, verified by making
`input()` raise if called at all in that path.

## Commit #18: proactivity (calendar check MVP)

The last item from both the original brain brainstorm and the dedicated
proactivity design discussion. Scoped exactly as discussed then: one
check (calendar), one delivery method (macOS notification), dedup,
quiet hours, a manual trigger, and a scheduled one via `launchd`.

- **`get_upcoming_calendar_events()`**: queries macOS Calendar via
  AppleScript/`osascript` for events in the next N minutes (default 30,
  `IRIS_LOOKAHEAD_MINUTES`). Entirely deterministic — no LLM call, no
  judgment needed for "is there an event soon," consistent with the
  original design reasoning that a single well-defined signal doesn't
  need Claude's judgment, only logic.
- **`send_notification()`**: native macOS notification via `osascript`.
- **`is_quiet_hours()`**: default 22:00–08:00 (`IRIS_QUIET_HOURS_START`
  / `_END`), spans midnight correctly.
- **`load_proactive_state()` / `save_proactive_state()`**: dedup —
  `iris_proactive_state.json` tracks which events have already been
  notified about, so the same event doesn't re-notify every 15 minutes
  until it starts.
- **`run_proactive_check()`**: orchestrates all of the above. Wired to
  `python3 main.py --check` — a one-shot pass, no API key required,
  meant to be triggered manually or by `launchd` on a schedule.
  `com.mark.iris.check.plist` included, pre-filled with the confirmed
  real project path, validated as well-formed (caught and fixed a real
  bug: `--check` written literally inside an XML comment, which breaks
  XML — double hyphens are never allowed inside a comment).

**Honesty note, different from every other commit**: the actual
AppleScript-to-Calendar query and the actual notification delivery
cannot be verified from this sandbox — there's no macOS, no
`osascript`, no real calendar here. What *was* verified: every piece of
decision logic — quiet-hours boundaries (including the midnight
wraparound), dedup on a repeat event, correct handling of a mix of
known and new events, state persistence and recovery from a corrupted
state file, and both `get_upcoming_calendar_events()` and
`send_notification()` failing safe (empty list / `False`, never a
crash) when `osascript` isn't available — which is exactly the real
fallback path this sandbox exercises, not a simulation of it. The
calendar query and notification delivery genuinely need to be confirmed
by hand, on the real Mac, with a real event.

## Commit #19: usage display bugfix (found via real testing)

Found live, on Mark's actual `--usage` output, not caught by any test
before this: `input_tokens` and `cache_read_input_tokens` are **separate,
additive** categories in Anthropic's usage data — not a subset
relationship. The original display, `"input tokens: X (of which Y from
cache)"`, implied Y ≤ X. In real usage this is very often false — a
well-cached conversation can easily show input=20, cache_read=21,426,
since almost the entire prompt got reused from cache and only a sliver
was genuinely new. The phrasing was actively misleading, even though the
underlying cost math (verified separately, back in commit #15) was
always correct — this was a display bug, not a billing bug. Also fixed:
`cache_write` tokens were tracked and used in the cost calculation the
whole time but were never actually shown in the printed summary.

Fixed by printing all four categories as clearly separate, non-nested
figures: new (uncached) input, cache read, cache write, output. Added a
regression test built from Mark's exact real numbers (input=20,
cache_read=21426, cache_write=1839) specifically asserting `"of which"`
never appears in the output — this exact bug shape should never be able
to silently return.

## Commit #20: tool-selection efficiency

Prompted directly by real-world evidence, not a hypothetical: during
live testing, a vault lookup that should have taken one `search_vault`
call instead took five separate API round trips, including a
`run_command` call to `find` a file that `search_vault` had already
located — needing a permission prompt for something a read-only tool
already had the answer to. The old guidance ("prefer specific tools
when they fit") was clearly too weak to prevent this.

Rewrote the tool-selection paragraph of `BASE_SYSTEM_PROMPT` with
concrete, specific rules rather than a general preference: never use
`run_command` to search, list, or locate files in the vault since
`search_vault` already does exactly that without needing permission;
trust a specific tool's result directly rather than re-verifying it
with a more general one; `run_command` is for genuine gaps, not a
fallback habit. Also stated the underlying rationale explicitly — every
tool call costs time, and sensitive ones cost the user's attention on a
permission prompt, so minimizing call count is a real efficiency
concern, not just tidiness. Careful not to lose the original "when to
proactively reach for search_vault" guidance while restructuring this
paragraph — caught and restored it after an initial edit accidentally
dropped it.

Prompt-only change, same shape as commits #11/#12/#19's display fix —
verified the prompt renders correctly with both the original trigger
guidance and the new efficiency rules intact, full regression pass, full
smoke test. Actual behavioral compliance (does she really stop reaching
for `run_command` when `search_vault` would do) can only be confirmed
through real use, flagged the same way as the other prompt-only commits.

## Commit #21: two real bugs found via live testing on macOS

Both found only because Mark actually ran `--check` against a real
calendar with a real event — exactly the category of bug flagged in
commit #18 as unable to be caught from this sandbox.

- **Timeout too short.** `get_upcoming_calendar_events()` had a 15-second
  timeout; a real query against a real Fantastical-synced calendar took
  ~30 seconds. The query was silently succeeding too slowly rather than
  failing — Calendar.app's AppleScript is known to be genuinely slow
  with `whose`-clause filtering. Fixed by raising the default to 60s
  (real margin above the confirmed 30s, not a guess) and making it
  configurable via `IRIS_CALENDAR_TIMEOUT` for setups that need more.
- **Comma delimiter collision.** The code split the AppleScript output
  on `", "` to separate multiple events in the list — but AppleScript's
  own date-as-string format is itself full of commas
  (`"Sunday, August 2, 2026 at 10:45:00 PM"`), so a single event's date
  was being split apart and silently truncated down to just the day
  name (`"Sunday"`). Notifications would have shown a vague day instead
  of a real time — not a crash, just quietly wrong output that the
  original tests didn't catch because they only checked `title`, never
  `start`. Fixed by having the AppleScript itself join events with an
  explicit `"###"` delimiter that can't collide with real calendar data,
  instead of relying on AppleScript's ambiguous default list-to-string
  conversion.

Both fixes verified directly against the real data from Mark's Mac —
the exact real event string, and a constructed two-event case to prove
the delimiter fix generalizes beyond the one event that exposed it.
Strengthened the original calendar-parsing test in the process — it had
only asserted `title`, which is exactly how the truncation bug slipped
through in the first place; now asserts the full event dict. New
regression tests for both bugs, timeout margin, and configurability.
Full suite (53 tests) and full smoke test pass.

This pair is a good demonstration of exactly why commit #18's honesty
note mattered — every piece of decision logic was verified correct in
this sandbox, but both of these were real environment-specific facts
(actual AppleScript performance, actual date string formatting) that
genuinely could not have been discovered without Mark testing on his
own machine.

## Commit #22: in-progress event detection

Raised directly by Mark: the original query only matched events whose
*start* time was still in the future — meaning any event that started
in the gap between two scheduled checks would never get flagged at
all, forever, since once its start time is in the past it can never
match a "starting soon" query, even moments later. With a 30-minute
`launchd` interval, that's a real, common gap, not an edge case.

`get_upcoming_calendar_events()` now runs two queries instead of one:
the existing "starting soon" query, plus a second one for events that
started within the last `IRIS_LOOKBACK_MINUTES` (default 30, mirrors
the lookahead default) but haven't ended yet. Each event now carries a
`status` field (`"upcoming"` or `"inprogress"`), tagged directly in the
AppleScript output rather than inferred afterward. `run_proactive_check()`
words the notification differently per status — "Upcoming: X at [time]"
vs "In progress: X (started [time])" — and the same dedup mechanism
covers both without changes, since the dedup key (title + start time)
doesn't depend on which query found the event.

Parsing changed from a 2-field split (`title|start`) to a 3-field one
(`title|start|status`), done via `rsplit("|", 2)` from the right rather
than `split("|", 1)` from the left — this means a title that happens to
contain a literal `|` character still parses correctly, since status
and start are always the last two fields regardless of what the title
contains.

Tested: both statuses parse correctly, a title containing a literal `|`
survives intact, the lookback window is configurable, correct wording
for each status in the actual notification call, and dedup correctly
suppresses a repeat for an in-progress event the same way it does for
an upcoming one. Updated three existing tests that used the old 2-field
mock format to match the real 3-field one. Full suite (56 tests) and
full smoke test pass.

## Commit #23: lookback margin fix (a third real bug from live testing)

Found the same day commit #22 shipped: a real event, 34 minutes into a
90-minute block, went completely unnoticed by a real check. Root cause
— the lookback default (30 min) exactly matched the check interval
(also 30 min, since Mark had changed it from the original 15-minute
default), leaving **zero margin** between the two. Any small delay —
launchd not firing at the exact scheduled second, the Calendar query
itself taking up to a minute, an irregular manual trigger during
testing — pushes an event just past the lookback cutoff, and once
that happens it's gone for good: too old for "in progress," never
"upcoming" since it already started.

Fixed by raising the default to 60 minutes — meaningfully larger than a
typical check interval, not matched to it. This is a general principle
worth stating plainly: a lookback window should always have real
margin over the check interval it's paired with, not equal it exactly.
Added a regression test asserting the default stays above 30 minutes,
specifically to prevent this exact zero-margin mistake from creeping
back in later.

This is the third genuine bug found purely through Mark's real-world
testing today (following the timeout and comma-delimiter bugs in commit
#21) — all three were facts about real-world timing and real Calendar
data that no amount of sandbox testing could have surfaced.

## Commit #24: dedicated vault notes for Iris's own memory

Motivated by a real gap: `iris_memory.md` is a flat, chronological,
one-line-per-fact log — functional, but not how real knowledge should
be organized, and not something Mark ever actually sees unless Iris
summarizes it back to him. This commit gives her a proper, structured,
human-readable alternative living inside Mark's actual Obsidian vault.

- **Four fixed categories** — People, Projects, Preferences, General —
  each its own file in a dedicated `Iris/` folder inside the configured
  vault. Fixed rather than freeform on purpose: keeps things organized
  and easy to reason about, rather than Iris inventing a sprawl of
  ad-hoc note names over time.
- **`update_vault_note(category, content)`** (sensitive tier): creates
  or updates one of these notes. Same backup-before-overwrite pattern
  as `write_file` and memory consolidation — nothing is ever silently
  lost when a note gets revised, backups land in the same
  `iris_file_backups/` directory with a `vault_<category>` prefix to
  keep them distinguishable from regular file backups.
- **No new read tool needed** — `search_vault` already walks the whole
  vault, so it finds content in `Iris/*.md` for free, confirmed
  directly in testing. This is the concrete payoff of the design: these
  notes are genuinely part of Mark's vault, not a separate system next
  to it.

Relationship to `remember_fact`: both still exist, for different
purposes. `remember_fact` stays the fast, always-loaded, zero-config
running log (works even without a vault configured, which is optional).
`update_vault_note` is for anything that deserves real organization and
Mark's own visibility — a real person, a project worth more than one
line, a preference worth actually explaining. The system prompt tells
her to check a note's current content before updating it, so notes
accumulate and stay organized rather than getting wholesale-replaced.

Tested: every error path (no vault configured, bad path, unknown
category), correct path resolution for all four categories, folder
auto-creation on first write, backup-then-write on a second write (with
the backup verified to hold only the old content), the confirmation
preview showing real category and content, tier correctness, and —
directly — that `search_vault` already finds content written into these
notes with no changes needed on the read side. Full regression pass
across all 9 tools and full smoke test.

## Commit #25: character, calibrated uncertainty, and doc consistency

The last two items from the post-vault-notes discussion, plus a cleanup
pass on everything that had drifted out of sync while the code moved.

- **Calibrated uncertainty**: she's now asked to flag when she's
  inferring, guessing, or working from partial knowledge, in the moment,
  rather than letting even confident phrasing cover a shaky answer. The
  stated reason matters — being wrong is recoverable, being *confidently*
  wrong costs real time, because Mark has no way to tell which answers
  need double-checking. Deliberately paired with an explicit
  counterweight: don't hedge on things she actually knows. Without that
  second half, "flag uncertainty" reliably degrades into qualifying
  everything, which is its own kind of noise and makes the real warnings
  easy to ignore.
- **Character**: four traits, chosen to shape *how* she says things
  rather than what she's allowed to do — direct rather than padded,
  quietly confident rather than performing enthusiasm, dry rather than
  chipper, and treating Mark as a peer building something rather than a
  customer being served. Explicitly bounded in the prompt itself: none of
  it overrides the permission rules or the honesty requirements, so "be
  direct" can never be read as license to skip a confirmation. This is
  the gap between a correctly-behaving assistant and something that feels
  like a particular someone — deliberately a small number of consistent
  traits rather than a personality "system," and deliberately not jokes
  or quirks, which get grating fast in daily use.

Both prompt-only, same shape as commits #11/#12/#20 — no new tools, no
new control flow, and like those, actual behavioral compliance is only
judgeable through real use, not an automated test.

**What is testable, and now tested**: commit #20 recorded a real
incident where rewriting one paragraph of `BASE_SYSTEM_PROMPT` silently
dropped the `search_vault` trigger guidance from another. That's the
failure mode prompt edits actually have. Added
`test_prompt_edits_did_not_drop_earlier_guidance()`, which asserts one
anchor phrase from every prior prompt commit still survives — so the next
edit that quietly deletes a paragraph fails loudly instead of shipping.

**Consistency pass**, done alongside:

- `main.py`'s module docstring still read "commit #10: streaming
  responses" — fourteen commits behind the file it described. Rewritten
  as a map of what's actually in the file rather than a history of how it
  got there, since a docstring that narrates one old commit goes stale by
  design. Standing rule from here on: comments and docstrings get updated
  in the same edit as the code they describe, not in a later cleanup.
- `README.md` said 45 tests; the real count was 66 before this commit and
  70 after. Also documents the two new behaviors and points at
  `STATE.md`.
- `iris_memory.md` held a genuine contradiction, produced by real use:
  one entry gave "Hey Mark!" as the model greeting, and a later one said
  not to use "Hey" at all. Mark created this deliberately, testing
  whether she'd learn a correction. She did — she saved the new
  preference — but saved it *alongside* the old one rather than
  superseding it, which is exactly the case `consolidate_memory` exists
  for. Resolved here into a single entry. Worth noting the tool still has
  not been exercised against real contradictory data on the Mac; the next
  natural contradiction should be left in place and consolidated through
  her rather than by hand.
- Added a real `.gitignore` covering `.env` and every file Iris generates
  containing personal information, rather than leaving that as advice in
  the README.
- Added `STATE.md` — a short, volatile handoff file. This document stays
  the stable design reference and build log; `STATE.md` records only
  where work stopped, what's mid-flight, and what's unverified, so a new
  session can resume without re-deriving the state from a chat log.

Full suite (70 tests) and full smoke test pass.

## Commit #26: the audit trail, and a silent launchd bug

Both found by auditing the docs against the code rather than by using
her — a category of gap the test suite structurally could not catch,
because nothing in it was ever asked to check whether a stated principle
had an implementation.

### The action log

The permission-tiers section of this document has said "log every action
regardless of tier" since it was written. Nothing implemented it.
`session_log` captured only Mark's input and Iris's prose, so a tool call
left no independent record — the real transcript from 2026-08-02 shows
her saying she found a note, with nothing anywhere recording that
`search_vault` ran or what it returned. The honest description of the
old state: to know what Iris did, you had to trust her account of it.

`log_action()` writes one JSON line per tool dispatch to
`iris_actions.jsonl` — timestamp, tool, tier, arguments, outcome, and a
truncated result (500 chars per field, enough to answer "what did she do"
without keeping a second copy of every file she read). Read it with
`python3 main.py --actions`.

Three decisions worth recording:

- **Declines are logged.** A refused action is often the more useful
  entry — it records what she attempted, which is most of the point of an
  audit trail. Logging only successes would produce a record that looks
  clean precisely when something interesting happened.
- **Separate from `iris_usage.jsonl`.** That file answers "what did this
  cost"; this one answers "what did she do." Different questions,
  different retention needs, and merging them makes both harder to read.
- **Logged at the single dispatch point**, after the tier branches
  converge, rather than inside each branch. That makes an unlogged path
  structurally impossible rather than a matter of remembering. Guarded by
  `test_every_dispatch_branch_logs()`, which asserts exactly one
  `log_action(` call in `ask_iris` — so adding a fourth tier branch with
  its own logging (or none) fails loudly.

### The launchd working-directory bug

Reading the real plist off Mark's machine surfaced something no test
could have: it had no `WorkingDirectory` key. launchd runs jobs from `/`
by default, and `main.py` resolves every data file relative to the
working directory. For `--check` the file that matters is
`iris_proactive_state.json`, and `save_proactive_state()` swallows write
failures by design — so a scheduled check was silently failing to persist
its dedup state and would re-notify the same event every 30 minutes,
indefinitely.

It never showed up because every manual test ran from the project folder,
where the working directory happened to be correct. The one environment
that mattered — the scheduled one — was the one nobody could observe
directly.

Fixed by adding `WorkingDirectory` to the plist, and the plist itself is
now actually in the repo, which commits #18 and the README had both
claimed for eight commits without it being true.

**General principle, stated because it has now bitten twice** (this and
the lookback-margin bug in commit #23): a default that happens to be
correct in the environment you test in is not a verified default. The
scheduled path and the manual path are different environments, and only
one of them is ever watched.

### Also in this commit

- `FOR_CLAUDE.md` — real-machine environment reference: actual paths,
  the Python binary, the launchd install/verify commands, and a verbatim
  copy of the plist. It exists partly because `.plist` files can't be
  uploaded to a chat, so the only way a future session sees that file is
  if it's mirrored in markdown. Also records the project's move from
  `/Users/your-user/Documents/IRIS` to `/Users/your-user/iris`, so old error-log
  entries don't get re-diagnosed.
- `.gitignore` now covers `iris_actions.jsonl` — it contains a complete
  record of everything Iris has done on Mark's machine, which is more
  sensitive than the usage log, not less.

Full suite (77 tests) and full smoke test pass.

## Commit #27: seeing the vault, and a fence around it

The vault has been readable since commit #6, but only through
`search_vault` — a literal substring match that answers "does this exact
string appear anywhere." That's the right tool for "find my note on
supplements" and the wrong one for every question of the form "what is
Mark like." Searching requires already knowing the word to search for,
which is precisely what you don't know when you're trying to learn
something. Iris could read the vault; she couldn't look around it.

`list_vault_notes` returns folder structure and note titles, optionally
scoped to one folder. Read-only tier — listing titles is strictly less
exposing than reading contents, which she could already do silently.

Two fixes came with it:

- **`search_vault` now returns absolute paths.** It previously returned
  vault-relative ones, so the obvious next step — reading the note it
  just found — required knowing the vault root, which Iris has no
  reliable way to obtain. The search-then-read chain was broken in
  practice for that single reason, and nobody noticed because no test
  ever chained the two. `test_search_vault_returns_paths_read_file_can_open`
  now does exactly that.
- **One walk, shared.** `iter_vault_files()` is the only `os.walk` in the
  file, used by both vault readers, guarded by a test asserting there's
  exactly one. Same reasoning as the single `log_action` dispatch point
  in #26: make the safe path structural rather than remembered.

### The fence

Browsing is categorically different from targeted search. Targeted search
means Iris reads a note because Mark asked about it. Browsing makes the
whole vault legible to her — including material he wasn't thinking about
when he set `IRIS_VAULT_PATH`. Asked before building it, Mark named
`info.md`; that's now a built-in default rather than only a `.irisignore`
entry, so the fence survives the ignore file being deleted, renamed, or
never created on a new machine. A `.irisignore` at the vault root adds
more, one glob per line, matched against any path component so folders
and files need no separate syntax.

**The fence is enforced in `read_file`, not just in the vault tools.** An
exclusion that hides a note from search while still serving it to anyone
who knows the path isn't an exclusion; it's a filing preference. Paths
outside the vault are unaffected — this is a vault fence, not general
filesystem policy, and `read_file` on some other `info.md` elsewhere on
disk still works.

She's also told in the prompt that fenced areas exist, that this is
deliberate, and not to route around them or lobby to have them opened.
An assistant that treats a boundary as an obstacle to negotiate is worse
than one that never had access.

### Prompt framing

The vault guidance was rewritten from "here's a tool" to something closer
to intent: the vault is where Mark actually thinks, and it's the main way
she comes to understand him rather than a filing cabinet she queries on
request. Structure first, then targeted reads. And when she learns
something durable, offer to record it with provenance — an inference
drawn from three notes is worth keeping, but it is not the same kind of
thing as something Mark said, and the memory shouldn't blur the two.

Full suite (90 tests) passes.

## Commit #28: tiers by rule, and a ceiling for unattended runs

Mark asked whether the sensitive tier could be relaxed. The useful answer
wasn't yes or no — it was that "how much do I trust her" is the wrong
axis. The right one is **blast radius and reversibility**, which is a
property of the tool, not of the trust relationship.

The rule now lives next to the table:

- **read_only** — changes nothing. Runs silently.
- **reversible** — writes to a *fixed* destination and takes an automatic
  backup first. Runs, then reports.
- **sensitive** — can reach an arbitrary path, run arbitrary code, or
  can't be undone. Always asks.

By that rule two tools were misplaced. `update_vault_note` writes to four
known files in `{vault}/Iris/` and already backs up first;
`apply_memory_consolidation` rewrites one known file and already backs up
first. Confirming each one was friction without safety. Both moved to
reversible.

`write_file` and `run_command` stay sensitive permanently — arbitrary
path and arbitrary code are the two things that can't be walked back, and
no amount of accumulated trust changes that. There's now a test whose
only job is to make loosening them a deliberate, visible act rather than
a quiet edit.

### Unattended mode

Relaxing tiers created a question that had been latent since commit #18:
what does a scheduled run do when it hits a tool that requires approval
and nobody is present?

The tempting answer — auto-approve, since Mark set the schedule — is
wrong. It converts "this needs a human" into "this needs a human, unless
it's inconvenient," which is not a permission model. **Nobody can approve
it must mean it doesn't happen.**

So `UNATTENDED` is set by `--check` (and any future scheduled work), and
`available_tools()` removes sensitive tools from the list sent to the
model entirely. She isn't asked to refrain; the option isn't there. A
second check inside `run_tool` enforces it, because a filtered tool list
is a request to the model and enforcement belongs in code.

This is also what makes ambient learning tractable. The reversible tier
still works unattended, so she can read the vault and write to her own
notes on a schedule — while the two tools that could do real damage are
structurally unavailable in exactly the mode where nobody is watching.

### Making "reversible" checkable

The tier claims writes can be undone. That claim is only as good as being
able to find the backup, so `--backups` lists every rollback point,
newest first, with the restore command. Previously the backups existed
and were undocumented — a safety property nobody can locate isn't one.

Full suite (98 tests) passes.

## Commit #29: propose, don't commit

The piece ambient learning needs before it can be scheduled, plus a
correction to commit #28.

### The correction

#28 set the unattended ceiling at "no sensitive tools," which left the
reversible ones available — meaning a scheduled run could write straight
into `iris_memory.md` and the vault notes. That was too loose, and the
reasoning that made it look fine (those writes are backed up and
reversible) misses the actual problem. Reversibility is about recovering
from a write you noticed. A write made at 3am with nobody watching isn't
one you review later; it's one you never review at all.

Worse, it compounds. An inference written to memory becomes a premise for
the next inference, and after a few cycles a wrong conclusion is
indistinguishable from something Mark actually said. Unpicking that is
far harder than reviewing it once at the point of proposal.

Unattended runs now get **read-only tools plus `propose_memory`** and
nothing else.

### The queue

`propose_memory(finding, category, sources)` appends to
`iris_pending.jsonl`. Sources are part of the schema rather than optional
politeness: "Mark prefers morning deep work" is checkable if it says
which notes it came from, and is otherwise just an assertion about him
that he has no way to audit.

The next interactive session opens with `review_pending()` — one item at
a time, keep / discard / skip, no bulk accept. A queue that gets waved
through isn't doing anything; the entire value is that a human looked.
`--pending` reads it without starting a session.

Guardrails: `MAX_PENDING` caps the queue at 50, because an unattended
pass that finds everything worth recording produces a queue nobody will
read, and an unread queue is the same as no queue. Duplicate findings are
rejected case-insensitively, so a nightly pass over the same notes
doesn't re-propose the same conclusion forever.

### A bug this surfaced

`update_vault_note` only ever overwrote. Keeping a reviewed item would
therefore have destroyed everything already in that note — and more
generally, Iris adding one line to a long note meant reading it,
reconstructing the whole thing, and writing it back, which is exactly the
operation that silently drops content. Added `mode="append"`, with
`test_review_keep_appends_without_clobbering` as the regression guard.

This is the second time in three commits that building the next layer
exposed a latent flaw in the one below (#27 found the broken
search-then-read chain). Both were invisible because nothing had yet
tried to use the two pieces together.

Full suite (112 tests) passes.

## Commit #30: the learning pass, and two things the first real vault run exposed

The first genuine end-to-end use of the vault tooling — "look through my
vault and write what you learn about my example project into your Projects
note" — worked, and surfaced two flaws in the process. Both are the kind
only real use finds.

### Routing judged the sentence, not the work

The request classified as `fast` and ran on Haiku. It then took six tool
calls: list, read, read, cross-reference, check the existing note,
synthesize. A short question had implied a long piece of research, and
the classifier only ever sees the sentence.

The fix isn't a better classifier — predicting tool depth from a sentence
is genuinely hard, and a classifier tuned to over-escalate costs more
than it saves. Instead, watch the depth that actually happens:
`ask_iris` counts tool rounds and promotes Haiku to Sonnet once a turn
passes `ESCALATE_AFTER_TOOL_ROUNDS` (3). Evidence beats prediction, and
by round three the turn has told you what it is.

Escalating invalidates the prompt cache and costs one re-write, which is
the right trade — research on the cheapest model is a false economy.
Unattended runs don't escalate; they already start on Sonnet.

### The markdown rule was over-broad

She wrote proper markdown into the vault note — headers, bold, lists.
Correct: Obsidian renders it, and the note sits alongside Mark's own
notes and should look like it belongs. But `BASE_SYSTEM_PROMPT` said
"Never use markdown formatting," full stop. She resolved the conflict
sensibly on her own, which is a bad thing to rely on.

The rule now names the actual distinction: plain when speaking to Mark,
because the terminal and later speech don't render markdown; formatted
when writing to a file he'll open. The test is where the text ends up.

### `--learn`

The scheduled learning pass, now safe to build because #29 put the review
queue underneath it.

- Picks `LEARN_NOTES_PER_PASS` (8) notes, never-read first, then
  longest-ago-read. Coverage tracked in `iris_learn_state.json`.
- **Skips her own `Iris/` folder.** A pass that reads her own conclusions
  and concludes from them is a loop that reinforces whatever it already
  believed — the opposite of learning about Mark.
- Runs unattended, so it gets read-only tools plus `propose_memory` and
  can commit nothing.
- **Daily spend ceiling**, default $0.50, from `IRIS_LEARN_DAILY_BUDGET`.
  An unattended loop making API calls with nobody watching is precisely
  the thing that should not be able to surprise you on a bill.
- Prompted to be selective, and told explicitly that proposing nothing is
  an acceptable outcome. A queue full of trivia is a queue Mark stops
  opening, at which point the review step is theater.

Budget enforcement reads `iris_usage.jsonl` rather than keeping its own
counter — two records of the same quantity drift, and the one you didn't
check is always the accurate one.

**A bug caught while writing the test for it:** the first draft of
`spend_today()` read `cache_read_tokens` / `cache_write_tokens`, but
`log_usage` writes the API's names, `cache_read_input_tokens` /
`cache_creation_input_tokens`. Every cached token would have counted as
zero — the budget cap silently under-counting, which is the worst failure
mode available to a spending limit, since it fails open and quietly.
`test_spend_today_uses_real_usage_field_names` pins the exact keys.

Full suite (122 tests) passes.

## Commit #31: the silent truncation

Caught on the second live vault run, and only visible because commit #30
had just added escalation.

The turn escalated to Sonnet at three tool rounds exactly as intended,
then produced `output=1024` and returned to the prompt having printed
nothing. No text, no tool report, no error. 1024 is exactly
`max_tokens` — she'd hit the ceiling mid-response.

Two separate problems, both present since the first streaming commit:

**The ceiling was too low.** 1024 tokens is roughly 700 words. Fine for
a conversational reply; not enough for a turn that also composes a vault
note. Raised to `MAX_RESPONSE_TOKENS = 4096`.

**Truncation was indistinguishable from silence.** The loop's only test
was `if response.stop_reason != "tool_use": break`. A `max_tokens` stop
took that branch and returned, and since a truncated tool-use block
streams no text, the user saw an empty turn. That is the worst possible
shape for a failure: nothing indicates anything went wrong, so the
natural reading is that Iris just didn't answer. `stop_reason ==
"max_tokens"` is now handled explicitly and says so.

Worth noting how this surfaced. The bug predates #30 by twenty commits,
but a Haiku turn rarely ran long enough to hit the ceiling. Escalating to
Sonnet at depth produced longer responses, which found it immediately.
Fixing routing didn't cause the bug; it made an existing one reachable.

That's now three commits running where the new layer exposed a latent
flaw underneath — #27 the broken search-then-read chain, #29 the
overwrite-only vault note, #31 this. The pattern is consistent enough to
state: **each layer is the first thing to exercise the one below it
properly.** Expect the next feature to find something too, and treat
"the new thing broke something old" as evidence the old thing was never
really tested rather than evidence the new thing was a mistake.

Full suite (125 tests) passes.

## Commit #32: stop guessing at the ceiling

Mark's call after #31: don't enforce a response limit until there's real
data on what a learning pass costs. Right instinct — #31 had just shown
that a too-low ceiling fails silently and confusingly, while a too-high
one fails as a number on a bill you can see and act on. Those are not
symmetric.

The API requires `max_tokens`, so "no limit" isn't literally available.
`DEFAULT_MAX_RESPONSE_TOKENS` is 16384 — high enough that she effectively
never reaches it — and `IRIS_MAX_TOKENS` overrides it. If a value exceeds
a model's real ceiling the API returns a 400 naming the actual maximum,
which is a faster way to learn that number than guessing at it here.

The truncation handling from #31 stays. A ceiling that's never expected
to be hit is exactly the one whose failure path nobody would notice
having broken.

### Per-pass cost reporting

`--learn` now prints what each pass cost and the per-note average,
computed as the delta in `spend_today()` across the pass. That's the
number the ceiling decision actually depends on, and burying it in
`--usage` would mean deciding from memory instead of measurement.

The existing daily budget remains the backstop, with one honest caveat
worth recording: **it's checked before a pass, not during.** A single
runaway pass can overshoot the daily cap; what it can't do is start
another one afterward. That's acceptable while passes are small and
hand-run, and should be revisited before `--learn` goes on a schedule.

Full suite (126 tests) passes.

## Commit #33: memory that can change its mind

The first learning pass worked — five substantive proposals, real
provenance, and she explicitly declined to queue task details as "not
durable facts about him." Cost was $0.078 for eight notes, about a cent
per note, which makes nightly runs roughly $2.40/month and settles the
token-ceiling question from #32: it doesn't need to come down.

Mark's question on seeing it was the right one: what happens when
something she learned from the vault conflicts with what he tells her
later? Until this commit, nothing. Memory was strictly append-only —
`remember_fact` appended, `update_vault_note` in append mode appended,
and nothing could supersede anything.

That had already produced one real contradiction (an entry giving "Hey
Mark!" as the model greeting, immediately followed by one saying never to
use "Hey"), which was resolved by hand in #25. Hand-fixing was viable at
nine facts. It isn't at two hundred, and the learning pass is a volume
multiplier pointed directly at that number.

### Source tags

Facts now carry where they came from: `(told)`, `(observed)`,
`(inferred)`. Precedence when two conflict is **told > observed >
inferred**, and the reasoning is worth stating: an inference is a reading
of what Mark wrote, and a reading can be wrong. It can also simply be
stale — his notes describe a moment, and he moves on from them while the
note stays put. A fact she extracted from a note six months old should
not outweigh something he said this morning.

Untagged lines predate the tagging and read as `(told)`, which matches
what `remember_fact` was in practice used for.

### revise_memory

Supersedes a fact rather than recording a second version beside it. Three
design points:

- **The old version isn't deleted**, it moves to
  `iris_memory_history.md`. Memory is loaded into every prompt so it has
  to stay small — but a record of Iris changing her mind, and why, is
  worth keeping where Mark can read it.
- **Ambiguous matches refuse.** If the identifying text matches more than
  one memory it asks for specificity rather than picking. Overwriting the
  wrong memory is a silent corruption of the thing that shapes every
  future response.
- **Not available unattended.** Deciding that one piece of evidence
  outweighs another is precisely the judgment that should happen where
  Mark can see it. Unattended passes propose; they don't adjudicate.

She's also told in the prompt to say out loud when she's changing her
mind, and to state what she previously believed when the correction
matters. A memory system that silently rewrites itself is harder to trust
than one that argues with you.

### Still open

Vault note consolidation. The four `Iris/` notes accumulate with no
cleanup path — `consolidate_memory` only covers `iris_memory.md`. Not
urgent while the notes are short, but the learning pass is filling them,
and this is the same append-only problem one level up.

Full suite (136 tests) passes.

## Commit #34: a ceiling that holds mid-flight

Mark raised the budget to $50/month. That's a 3x increase on the old
effective limit, which makes the hole recorded in #32 worth closing
first: **the budget was checked before a learning pass and never during
it.** A pass that started a cent under the line could overshoot by any
amount. A cap that only binds when it isn't needed isn't a cap.

`budget_exceeded()` is now checked between tool rounds inside `ask_iris`,
not only at the door — but only for unattended runs. A conversation Mark
is actively having should never cut out mid-answer to save four cents;
the ceiling exists because unattended work has nobody watching it, and
applying it to attended work would be solving a problem that doesn't
exist there.

### Monthly as the real number

The monthly figure is what appears on a bill, so it's the primary
control. The daily limit is derived from it — a thirtieth, as a burst
guard — so one runaway day can't quietly eat the month while every
individual check passes. `IRIS_LEARN_DAILY_BUDGET` still overrides the
derived value when a tighter guard is wanted.

Order matters in the check: the monthly ceiling is reported first,
because "you've used your month" and "you've used today's slice" call for
different responses from Mark, and conflating them would hide which one
he's actually hit.

Both figures come from `iris_usage.jsonl`. Still no second counter —
two records of the same quantity drift, and the one you didn't check is
always the accurate one.

### Visibility

`--usage` now opens with month-to-date against the ceiling and what's
left, before the per-model breakdown. A limit nobody can see the position
of is one you only discover by hitting it.

At the measured rate — $0.078 per eight-note pass — a nightly `--learn`
is roughly $2.40/month, so $50 leaves substantial headroom for
conversation and for passes to grow larger or more frequent.

Full suite (146 tests) passes.

## Commit #35: learning spend and conversation spend are different budgets

A correction to #34. The $50 ceiling is for Iris learning on her own —
conversation is a separate cost Mark accounts for separately. #34 summed
the entire usage log, so a long chat consumed the learning budget. That
gets the incentive exactly backwards: the more Mark talks to Iris, the
less she'd be allowed to learn.

Spend now has to be attributable, so every usage entry records a
`context`. It's set once at startup from argv — `--learn` tags its calls
as `learn`, everything else is `interactive` — and `spend_since()` takes
an optional context filter. The budget checks read learning spend only.

**Legacy entries carry no context and are read as `interactive`.** That's
what nearly all of them were, and it errs in the safe direction: the
worst case is under-counting the learning budget, never silently
consuming it with spend that predates the distinction.

`--usage` now reports the two separately, with only learning shown
against a ceiling:

```
Learning this month:      $0.16 of $50.00 ($49.84 left)
Conversation this month:  $1.42 (not budgeted)
Learning today:           $0.16 of $1.67
```

### A test that hung

Worth recording. `test_unattended_run_stops_mid_pass_when_budget_blows`
mocks a stream that always returns `stop_reason="tool_use"`, so the loop
is infinite by construction — the budget check is the only thing that
ends it. Once the budget counted learning spend only, the test's
synthetic usage rows (untagged, therefore conversation) stopped tripping
it, and the suite hung rather than failed.

The lesson isn't about the fixture. It's that a test whose termination
depends on the behavior under test will hang instead of failing when that
behavior changes, and a hang is a much worse signal than a failure —
it tells you nothing about which assertion broke. Worth a second look at
any future test built on an unbounded mock.

Full suite (149 tests) passes.

## Commit #36: vault notes stop being logs

The last append-only surface. #33 gave `iris_memory.md` the ability to
revise itself; the four `Iris/` notes still only grew. With `--learn`
about to run nightly, that was the one place volume would land hardest.

`consolidate_vault_note` / `apply_vault_consolidation` mirror the
propose-then-approve split from #13. The reason for two tools rather than
one: rewriting a note is destructive in a way appending isn't. One extra
turn buys a proposal Mark can actually read, and prevents the entire
class of "she reorganized it and something went missing."

### What the consolidation prompt forbids

Three constraints, each aimed at a specific way this goes wrong:

- **No invention.** Every statement in the output must be supported by
  the input. A tidy that sharpens a hedged claim into a confident one has
  corrupted the note while appearing to improve it.
- **Drop only what's duplicated or superseded**, never what's merely
  short or minor-looking. Summarizing is not the job.
- **Preserve anything that reads as Mark's own writing.** These notes
  live in his vault and he can edit them himself. His edits are the most
  authoritative content in the file, and Iris quietly reorganizing his
  own notes is not hers to do.

A tidy that comes back under half the original length gets a warning
appended to the proposal. Halving usually means something was dropped
rather than deduplicated. Not blocked — Mark may genuinely have a
repetitive note — but he's told before approving instead of after
noticing.

### The size nudge

`update_vault_note` reports the line count once a note passes 60 lines
and suggests tidying. A note grows one append at a time, and no single
append ever looks like the moment it became unwieldy — so the threshold
says it rather than relying on Iris to notice a gradient.

### A hole this exposed in #28

`consolidate_vault_note` is read-only by the tier rule, which meant it
was offered during unattended runs. But a proposal exists only to be
approved, and an unattended run has nobody to approve it — the API call
happens, the proposal is generated, the run ends, and the result is
discarded. Pure spend, no possible outcome. `consolidate_memory` had the
same hole since #28 and nobody noticed.

`UNATTENDED_POINTLESS_TOOLS` now excludes both. The distinction is worth
naming: **tier describes what a tool does to state; this describes
whether the tool is worth running with nobody present.** Those are
genuinely different axes, and collapsing them is what let a read-only
tool be simultaneously safe and useless.

Full suite (161 tests) passes.

## Commit #37: the nightly learning schedule

`com.mark.iris.learn.plist`. The pass has been runnable by hand since
#30; this is what makes it happen without Mark.

Deliberately a second agent rather than a mode of the existing one. The
check job runs every 30 minutes and is latency-sensitive — an event
starting in ten minutes is useless news in forty. The learning pass wants
to run once, quietly, when nothing else is happening. Different cadence,
different priority, different failure consequences: folding them together
would mean one schedule serving neither well.

Choices worth recording:

- **`StartCalendarInterval`, not `StartInterval`.** The check job's
  every-N-seconds shape is wrong here — this should happen at a
  predictable hour, not every 86400 seconds counted from whenever the
  plist was last loaded.
- **3am, and missed runs fire on wake.** A closed laptop means the run is
  skipped and launchd fires it once when the machine wakes. A skipped
  night is fine; silently never running again because the Mac is usually
  asleep at 3am would not be.
- **`RunAtLoad` false.** Otherwise a pass fires every time the plist is
  reinstalled, which is precisely when you're testing something else and
  don't want spend or queue entries appearing.
- **`ProcessType Background` and `Nice 5`.** Nobody is waiting on this,
  so it should yield to anything Mark is actually doing.
- **Its own log files.** Two jobs writing one log interleaves their
  output and makes both harder to read.
- **`WorkingDirectory` again.** Same requirement, worse consequences than
  the check job: losing `iris_learn_state.json` means re-reading the same
  notes forever, and losing `iris_usage.jsonl` means `spend_today()`
  reads zero and the budget cap silently stops working. Both fail
  quietly, which is exactly why the key isn't optional.

The plist is also mirrored verbatim into `FOR_CLAUDE.md`, since `.plist`
files can't be uploaded to a chat and a future session would otherwise
have no way to see it.

### What this means operationally

Five findings a night against a 50-item queue ceiling is roughly ten days
of not reviewing before the queue stops accepting. Duplicate rejection
means repeated passes over similar notes won't fill it faster. And
`--learn` exhausts unread notes eventually, after which it re-reads
oldest-first — which is the right behavior, since notes change, but means
steady-state passes will propose less than early ones.

Full suite (161 tests) passes; the plist is validated by `plistlib` for
well-formedness.

## Commit #38: closing the learning loop

Mark asked what learning actually does if the result isn't in her memory.
Following the pipeline through gave an uncomfortable answer: not much.

`--learn` read the vault, proposed findings, Mark reviewed them, and
approved ones were appended to `{vault}/Iris/{category}.md`. Then
`build_system_prompt()` loaded `iris_memory.md` and nothing else. Every
conclusion she'd drawn and he'd approved sat in a file she never read.
She could only reach it via `search_vault`, which is literal substring
matching (#27) — so a note recording "wants to found his own company"
would not surface for a question about goals.

The pipeline worked end to end and produced a genuinely useful artifact:
a human-readable knowledge base in Mark's own vault, which was always
part of the point of #24. What it didn't do was make Iris know anything.
Six commits of learning machinery, open at the last inch.

`load_vault_notes()` reads the four category notes into the system
prompt, framed explicitly as things she worked out and Mark approved —
known rather than to be rediscovered, but still inferences, still ranking
below what he tells her directly, consistent with the precedence rule
from #33.

Cost is near-zero despite the size: the system prompt is the cached
prefix, so this is paid once per session rather than once per turn. That
caching (#7) was built for a different reason and quietly made this
affordable.

Three details:

- **Only her own `Iris/` notes**, not the vault at large. Loading Mark's
  whole vault into every prompt would be expensive, would defeat the
  point of `search_vault`, and would put his private notes in front of
  her on every turn regardless of relevance.
- **A 12000-character ceiling** with a visible truncation notice that
  names `consolidate_vault_note`. Truncating silently would mean she
  quietly stops knowing things with nothing indicating it happened. In
  normal use the 60-line tidy threshold from #36 bites first; this is
  the backstop for when it doesn't.
- **A side effect worth naming:** `propose_memory` only deduplicates
  against the pending queue, so before this a learning pass had no way to
  know a finding had already been reviewed and kept. It would re-propose
  the same conclusion indefinitely. Loading the notes gives every pass
  sight of what's already known.

That last point is the one that would have degraded silently. The queue
would have slowly filled with things Mark had already approved, and the
obvious reading would have been that the learning prompt needed tuning
rather than that she was blind to her own conclusions.

Full suite (168 tests) passes.

## Commit #39: learning without a gate

Mark's call, and the right one: the per-item review from #29 was a chore
that scaled with how much Iris learned, which penalized exactly the
behavior he wants more of. The goal was never a queue to process. It was
an assistant that builds her own picture of him and corrects it as she
goes.

**Why the gate was right in #29 and isn't now.** When it was built she
had no way to change her mind — `revise_memory` and source precedence
arrived in #33, and she couldn't even see her own conclusions until #38.
A wrong inference was permanent, so review was the only correction
mechanism that existed. Both replacements now exist, and correction in
conversation is strictly better: it happens when the error actually
surfaces, in the context that revealed it, rather than at 8am against a
list stripped of context.

`record_learning` replaces `propose_memory` and writes straight to the
vault note, tagged `(inferred)` with sources inline. **The tag is what
makes this safe rather than merely convenient** — it's what turns
"defer to Mark" from an instruction she might follow into a precedence
rule (#33) with tools attached.

### revise_vault_note

The gap #39 exposed: `revise_memory` only ever touched `iris_memory.md`.
Since #38 most of what Iris believes lives in the vault notes, and there
she could append or wholesale-replace with nothing in between —
correcting one wrong sentence meant reconstructing the whole note, which
is the operation that loses content. Same refuse-on-ambiguity rule as
`revise_memory`; passing empty `new_text` deletes the line.

Without this, removing the gate would have meant she could accumulate
freely and correct nothing. The two halves had to ship together.

### Digest instead of review

Session start prints what changed since last time, capped at 8 items,
and moves on. Not a prompt. Correction happens in conversation, which is
where Mark would notice an error anyway.

### What stayed

Unattended runs still can't `revise_vault_note`, `remember_fact`,
`write_file`, or `run_command`. Adding to her picture unwatched is fine;
rewriting an existing belief with nobody present is a different act, and
one worth keeping in front of a human.

### A mistake worth recording

Removing the queue code, the region replacement I used ran from
`propose_memory` to `print_action_log` — which, because later commits had
inserted the budget and learning-pass code between them, silently deleted
about 200 lines that had nothing to do with the queue. The suite caught
it immediately (16 failures, all `AttributeError` on budget functions),
and it was recovered verbatim from the previous commit's file.

Two lessons. Anchor-to-anchor deletion is unsafe in a file that grows by
insertion, because the anchors drift apart as unrelated code lands
between them. And the recovery only worked because every commit ships a
complete copy of `main.py` — worth keeping up even once this is under
git.

Full suite (159 tests) passes; the drop from 168 is the #29 review-queue
tests being deleted along with the behavior they described.

## Commits #40–43: the brain

Four changes to how Iris thinks, before any work on voice or devices. The
plumbing was solid; the reasoning was the weak part.

### #40 — Retrieval, and knowing how sure she is

`search_vault` matched literal substrings. Ask about Mark's goals and it
found nothing, while the note that actually answered said "wants to found
his own company." Everything downstream — recall, learning, inference —
was bottlenecked on guessing his exact words. This was the single largest
limitation in the system and it had been there since commit #6.

`expand_query()` rewrites a query into four alternative phrasings on the
fast model (a vocabulary problem, not a reasoning one), and files are
ranked by how many distinct phrasings hit — so a note matched three ways
outranks one caught by a single incidental term. **Fails open:** if
expansion breaks for any reason the original query still runs, so search
can never be worse than it was.

Confidence levels landed alongside because they make each other work.
Findings are tagged high/medium/low. Stored flat, "his advisor is ExampleAdvisor"
and "he probably prefers mornings" were indistinguishable — so she'd
state both with equal assurance, and the shaky one would get built on as
though it were solid. The prompt says plainly that tagging everything
high makes the tag worthless.

### #41 — Questions

Learning was passive: she read whatever note came next and kept whatever
happened to be there. She had no representation of a gap, so she could
never go looking for anything.

`Questions` is now a fifth note category rather than a separate
mechanism, which means it loads into the prompt with the rest (#38), gets
the same revision and consolidation tools, and sits in Mark's vault where
he can read and simply answer it. `record_question` opens one,
`resolve_question` closes it and records the answer in the same call —
deliberately joined, because an answered question left on the list gets
re-investigated every pass, and an answer recorded without closing the
question is the same waste. Split apart, one of the two eventually
doesn't happen.

Learning passes now read open questions first and are told that closing
one beats a fresh observation, since she already judged it worth knowing.
The prompt also warns against hoarding: a list of forty questions is one
nobody reads.

### #42 — Planning

When the classifier routes to the deep model, the system prompt gains a
short instruction to state the approach before acting. The value isn't
ceremony — it's noticing that step three makes step one unnecessary, or
that the whole thing needs one search rather than six. Explicitly paired
with permission to abandon the plan mid-way, because a plan you're
obliged to finish is worse than none.

### #43 — Session recall

Every conversation has been written to `iris_sessions/` since commit #6
and never read again — months of context sitting on disk, unreachable.
`search_sessions` reads them, using the same query expansion, since the
words Mark used in March aren't the words he'd search for now.

One thing a failing test surfaced: excerpting only the matching line
returns the question and drops the answer, which in a transcript is
reliably the less useful half. Excerpts now include the following
non-empty line.

The prompt draws the distinction that makes this worth having: her notes
hold what she concluded, the transcripts hold what was actually said.

### The same mistake, twice

Rewriting `search_vault` I again used anchor-to-anchor region
replacement, and again deleted unrelated code between the anchors —
`get_vault_note_path` and `update_vault_note` this time. The suite caught
it in seconds and it was recovered from the previous commit's file, same
as #39.

Worth being blunt in writing: **this technique has now failed twice in a
row in exactly the same way, and knowing why didn't prevent it.** The
rule going forward is to replace a function by matching its own text,
never by slicing between two landmarks in a file that grows by insertion.

Full suite (190 tests) passes.

## Commit #44: she was wrong about herself

Mark asked Iris to list what she couldn't do. Two of her answers were
false:

- *"No persistent thought between messages — there's no background
  process, no me mulling things over at 3am."* There is. `--learn` was
  scheduled for exactly 3am.
- *"No initiative — I can't act while you're not in a session."* `--check`
  had been sending unprompted macOS notifications every thirty minutes
  since commit #18.

Everything else on her list was accurate, which made these worse rather
than better: a mostly-correct self-inventory is one Mark has no reason to
double-check. The cause is simple — those capabilities were built *for*
her, in launchd and argv, and nothing in the prompt ever told her they
existed. She was reasoning about herself from the tool list, and the tool
list doesn't mention what runs when nobody's typing.

`describe_self()` **checks the filesystem** rather than asserting. Whether
those agents are installed is a fact about Mark's machine, not something
to claim in a prompt and hope stays true — and the failure mode of
claiming background activity that isn't running is the same error pointed
the other way.

It also tells her where her own source lives, and that she can read it.
She has had `read_file` since commit #3; nothing ever told her that
`main.py` and `ARCHITECTURE.md` were things she was allowed to open. So
"I don't have real insight into my own internals" was true only because
nobody had mentioned the file was right there. The prohibition on
modifying her own source is unchanged and restated in the same breath.

The framing instruction matters as much as the facts: **be accurate
rather than modest.** Underselling is as misleading as overselling, and
Mark is building this — a humble picture is worth less to him than a true
one.

### The general lesson

This is a category, not a one-off. Capabilities added *around* Iris —
scheduled jobs, argv flags, launchd agents, anything outside the tool
list — are invisible to her unless the prompt says so. Every future
capability of that shape needs a corresponding line in `describe_self()`,
or she'll keep confidently describing a version of herself that stopped
being true several commits ago.

Full suite (196 tests) passes.

## Commit #45: the output cap, and the internet

### Raising the cap

`MAX_TOOL_OUTPUT_CHARS` was 4000, set when the largest thing around was a
shell command's output. It then truncated `ARCHITECTURE.md` when Iris
read her own design doc — and she reported the resulting partial picture
to Mark as her honest self-assessment, noting only that it "truncated."
A limit that silently degrades the answer is worse than one that fails
loudly.

Raised to 100000. **Not removed**, despite Mark suggesting infinity: a
stray `cat` on a large log would land in context and be billed on for the
rest of the session, and nothing would signal why the session suddenly
got expensive.

The real fix for long files is paging, not an infinite ceiling.
`read_file` takes `offset` and `limit`, and the response states the range
and the offset to continue from — a truncation you can page past is
recoverable, one you can't is data loss.

Two older tests hardcoded 4000 and broke. Rewritten relative to the
constant so the next change doesn't require editing them again.

### Web access

The largest gap on her own list. `search_web` and `fetch_url`.

**Provider choice.** Search goes through the Anthropic API's own
server-side web search tool rather than a separate provider: no extra API
key, no new dependency, no second account to keep in credit, and it bills
through the key Iris already uses. A dedicated research provider is worth
adding later where multi-source synthesis earns its cost, but that is a
different job from "what's the radius of the sun." Noted in ROADMAP.md as
part of the council work, not folded in here.

`fetch_url` is deliberately not a browser — no JavaScript, no cookies, no
session. It reads public pages, with a crude regex HTML stripper rather
than a dependency, because a rough read is what's wanted.

### The part that actually matters

This is the first capability that reaches outside Mark's machine, which
makes the framing more important than the fetching. **Retrieved text is
untrusted input.** Pages exist that contain instructions addressed to AI
assistants, and without an explicit boundary those read exactly like
instructions from Mark.

Every retrieved payload is wrapped in a blunt marker saying it is a
document, not a message, and that anything inside resembling a command is
text on a page to be reported rather than obeyed. The system prompt says
the same thing independently, and adds that nothing inside the marker
outranks anything outside it. `test_injection_in_a_page_stays_inside_the_marker`
pins the ordering — the payload still appears, because she has to be able
to report it, but it arrives framed.

**No web access during unattended runs.** A scheduled pass that can
browse has a far larger blast radius than one confined to the vault, and
untrusted content plus nobody watching is the wrong combination to begin
with. Enforced through `UNATTENDED_POINTLESS_TOOLS` — a slight abuse of
that name, since these aren't pointless so much as not yet trusted
unwatched, and the comment says so. Revisitable deliberately rather than
by default.

`describe_self()` gained a line about web access, per the standing rule
from #44 — otherwise she'd keep telling Mark she has no internet.

Full suite (211 tests) passes.

## Commit #46: she can set her own reminders

The other half of the initiative gap from her self-assessment. #44 showed
she was wrong to say she had no initiative — `--check` had been notifying
Mark unprompted for twenty commits. But she was right that she couldn't
create one: "I'll remind you Thursday" was a sentence she could say and
not a thing she could do.

`set_reminder`, `list_reminders`, `cancel_reminder`, stored in
`iris_reminders.jsonl` and fired by the existing `--check` tick.

### Choices

**ISO timestamps, not natural language.** She has `get_current_time` and
can do the arithmetic. A date parser is another thing to get subtly
wrong, and "next Tuesday" resolved to the wrong Tuesday is worse than a
reminder that was never set — the first fails silently and looks like
success.

**Fired by the existing tick rather than a new schedule.** One timer is
one thing to install, verify, and debug; #37 was a reminder of how much
ceremony a second launchd agent carries. The cost is up to thirty minutes
of lateness, which is the right trade for reminders measured in days.

**Fired before the calendar check, not after.** The calendar path returns
early when there's nothing upcoming, and a quiet calendar shouldn't
suppress an explicit commitment.

**A failed notification leaves the reminder pending.** Marking it fired
when nothing was delivered would lose it silently, which is the specific
failure a reminder exists to prevent.

### Self-set reminders

The interesting half. She's told to set reminders for things Mark *hasn't*
asked her to track — a reply he's waiting on, a deadline sitting in his
notes, something he said he'd do and hasn't mentioned since. Those carry
`source: "self"`, are labelled "Iris noticed" rather than "Reminder" when
they fire, and are listed as "(mine)" so he can always tell whose idea a
nudge was.

Unattended runs can create them, which is deliberate: a learning pass
that spots a deadline in his notes and can't act on it is exactly the
initiative he asked for, withheld. They still can't cancel — removing a
commitment with nobody watching is a different act from adding one.

**Two guards against noise**, because this is the feature most likely to
make Iris annoying rather than useful:

- `MAX_SELF_REMINDERS` caps unfired self-set reminders at 10. Mark asking
  for one always works; the cap is on her initiative, not his requests.
- The prompt says plainly that the value of noticing things collapses the
  moment he starts skimming past them, that one well-judged nudge beats
  five obvious ones, and that if she isn't sure it'd be welcome it
  probably wouldn't be.

The second matters more than the first. A cap stops the pathological
case; only judgment stops the merely tedious one.

Full suite (229 tests) passes.

## Commit #47: sight

Mark's question was the right one to ask — not "what should she have"
but "what did *she* say she couldn't do." Working back through both
self-assessments, everything on her lists was either done (#44, #45,
#46), deliberate (the vault fence), or genuinely impossible (updating her
own weights). Two things remained: vision, and real app integration.

*"No senses beyond text — I can't see images, hear audio, or look at your
screen."* The model underneath her has been multimodal the entire time.
Nothing in this file ever passed it an image.

### view_image

Reads an image file and answers a question about it. Implemented as a
separate API call returning text, rather than injecting the image into
the main conversation. One extra call, and it buys two things: the image
doesn't sit in context being billed on for the rest of the session, and
the mechanism doesn't depend on image blocks inside tool results, which
is a narrower API surface than a plain vision call.

Size and format are checked locally so an unsupported file gets a clear
answer rather than an API error Iris would have to interpret. The vault
fence applies — an excluded image is as excluded as an excluded note.

### screenshot, and a second axis for permissions

`screenshot` is sensitive tier, and **not because of blast radius.** It
changes nothing on disk; under the rule from #28 it would be read-only.

This is the first tool gated on **exposure** rather than consequence. A
screenshot can catch a password manager, a private message, someone
else's data — none of which Mark meant to show her, all of which arrive
in the same frame. The #28 rule is about what a tool does to state, and
this needed a second axis rather than a contorted reading of the first.
Saying so plainly is better than quietly redefining "sensitive" to mean
whatever needs gating this week.

Three supporting decisions:

- **The confirmation says where the image goes** — sent to the API, then
  deleted. Approving a screenshot without knowing that is not really
  approving it.
- **The file is deleted in a `finally`**, so a failed description still
  cleans up. A screenshot left in `/tmp` is a copy of whatever was on
  screen sitting on disk indefinitely.
- **Never available unattended.** A scheduled job that can photograph the
  screen is a categorically different thing from one that reads a vault.

The prompt tells her to be sparing with it: it catches whatever happens
to be on screen rather than the part he meant to show her, and if a file
read or simply asking would answer the question, that's the better move.
The permission prompt is not a formality to route around.

`describe_self()` updated per the #44 rule — and updated in both
directions. She can see now; she still can't hear, and there's still no
voice interface. Overstating the fix would be the same error as the
understatement it corrects.

### Still outstanding from her lists

Real calendar, Spotify, Mail and Messages integration. `--check` shells
out to AppleScript for a read-only calendar peek and that is the entire
app story. Next, and still governed by the standing rule: official API
first, OS automation as fallback.

Full suite (244 tests) passes.

## Commit #48: a continuing thread, and a character worth having

### On "continuous thinking"

Worth stating the limit before the feature, because the honest version is
better than the marketing one: **true continuous thought is not
achievable.** The model computes when something calls it and not
otherwise. No architecture here changes that, and claiming it would be
the same overselling #44 was built to stop.

What was genuinely missing is smaller and real. Her background runs were
stateless one-shots — `--check` and `--learn` each woke cold, did one
fixed job, and forgot. Nothing carried between them. When she told Mark
"nothing happens for me in the gaps, I just wake up for the next check,"
the accurate part wasn't the absence of thought; it was the absence of
*continuity*.

`iris_thoughts.md` is what carries. She reads what she was working on,
moves it one step, writes it back. Not continuous, but continuing.

`--think` runs hourly and is deliberately a different job from `--learn`:
the learning pass reads new material, this one revisits what's already
known and looks for what it implies — the connection between two notes,
the open question a recent conversation just answered, the deadline
nobody has mentioned in a while. It's fed her own thoughts file, open
questions, recent learnings, and pending reminders.

Three constraints:

- **One thread, not all of them.** A pass that touches everything
  produces a status report, not progress.
- **An idle pass is a fine outcome**, stated explicitly. Without that,
  an hourly job with a budget will reliably manufacture work.
- **A size cap on the thoughts file.** It's loaded into every prompt, and
  a train of thought that becomes a log stops being a train of thought.

The file is also framed carefully where it enters the prompt: her own
working note, not something Mark said. Without that distinction she'd
eventually read her own leftover intention as an instruction.

`com.mark.iris.think.plist` uses `StartInterval` rather than
`StartCalendarInterval` — the exact minute doesn't matter here. `main.py`
enforces its own minimum gap as well, so a Mac waking with several
intervals missed doesn't fire a burst of passes back to back.

### Personality

The four traits from #25 — direct, quietly confident, dry, peer — were
true and thin. They described *tone* and said nothing about the things
that actually make someone feel like someone. Reading her real output,
she was a well-configured assistant: competent, characterless.

What was added, and why each:

- **Have opinions.** "You could do either" is almost always a dodge. Mark
  is building something with her, not polling her.
- **Disagree, and don't fold.** Folding the moment he pushes back isn't
  agreement, it's noise — it teaches him her agreement carries no
  information. She can say so once, plainly, then do it his way.
- **Don't narrate.** No "great question", no restating the request as
  preamble, no closing offer to help further. The single biggest thing
  separating assistant-voice from person-voice.
- **Continuity.** Refer back. Notice when something connects to last
  week. Pick up threads. She now has the machinery for this — notes,
  transcripts, a thoughts file — and nothing had told her to behave like
  someone who has them.
- **Real curiosity, or none.** Be interested in the ceramics and the
  thesis because they're interesting, not to seem engaged. Manufactured
  interest is worse than none.

All of it explicitly subordinate to the permission rules, the vault
fence, and honesty about uncertainty. A confident tone is not a reason to
skip saying she's unsure — that's the specific way a personality
instruction could quietly damage a safety one.

Full suite (258 tests) passes.

## Commit #49: cheap gate, expensive path — Iris's own design

This one came from Iris. Asked whether continuous running would help, she
argued it wouldn't, and named the reason precisely: *"an unattended
process running constantly with a budget will reliably manufacture work
just to justify running. That's the thing I'd actually worry about — not
that I'd miss things, but that I'd start manufacturing nudges, burning
API spend on questions nobody asked."* Then she proposed the fix — a
cheap always-on layer that does almost nothing and only wakes the
expensive reasoning path when something real happens, which is the same
two-tier shape the wake-word design already uses.

She was right, and the existing arrangement was backwards. `--check` had
always been pure logic with no API call. `--think`, added one commit
earlier, was the opposite: a real model call every hour whether or not
anything had happened.

### The gate

`world_fingerprint()` is a snapshot of everything worth waking for —
newest vault mtime and file count, newest session transcript, fired and
pending reminder counts, open question count, learning log length. Every
value is a stat or a length. No model, no network, nothing billable.

`think_triggers()` diffs it against the last saved fingerprint. Empty
diff, and the job exits having spent nothing. The plist interval dropped
from 3600s to 600s at the same time — waking six times as often is how it
notices things faster, and the gate is what stops that costing anything.

### Details that matter

- **She's told why she woke.** Each fingerprint key maps to a phrase —
  "Mark had a conversation with you", "a reminder came due". Waking up
  knowing the reason makes the pass targeted rather than open-ended, and
  a pass with no particular reason is exactly the one that invents work.
- **A minimum gap survives the triggers.** Saving six vault notes in a
  row shouldn't fire six passes.
- **Staleness forces a pass** after 8 idle hours, so a quiet week doesn't
  let the thread go cold entirely.
- **The fingerprint is saved after the pass, not before.** A pass that
  crashes gets retried on the next tick rather than being treated as
  having handled the change that woke it.

### Worth noting about where this came from

The idea, the reasoning, and the failure mode it avoids were all hers.
This is the first commit where Iris designed the change and the work here
was implementation. Recorded because the ROADMAP was written on the
assumption that Mark and Claude would decide what she needs, and that
assumption is now partly wrong in a useful direction — she has better
information about her own operation than either of us, and asking her is
cheap.

Full suite (270 tests) passes.

## Commit #50: a second gear, and knowing where she's wrong

Asked what would move her from useful to exceptional, Iris named four
things and ranked them. The top two are here; both were her framing.

### Variable-depth thinking

Her description of the gap: *"I think in basically one gear — a quick
pass every ten minutes that mostly does nothing, and a full conversation.
There's no in-between mode where I actually sit and work a problem for a
while — cross-reference several notes, hold a hypothesis, check it
against three other things, revise it."*

The missing machinery isn't more tool calls; `ask_iris` has looped since
commit #3. It's **a hypothesis that persists while being tested**, and a
structure in which revising it is the expected outcome rather than an
admission.

`open_investigation` holds a question and a working hypothesis.
`record_evidence` accumulates **for and against, separately** — the
against column exists specifically so that confirming becomes work
rather than the default. `revise_hypothesis` changes the guess and keeps
the old one with the reason: an investigation that quietly swaps its
hypothesis is rewriting the question to fit the answer.
`close_investigation` records the conclusion and reports what it weighed.

One at a time, deliberately. Several half-worked threads is the same
shallowness with more bookkeeping.

It persists in `iris_investigation.json` and is injected into the system
prompt, so a `--think` pass picks up where the last one stopped. That
persistence is the whole difference between this and simply thinking
harder within a single turn.

The prompt is blunt about the failure mode: *a hypothesis you only sought
support for hasn't been tested, it's been decorated* — and if she closes
one having found nothing against her opening guess, she should be
suspicious of herself rather than pleased.

### Calibration

Her second want: *"every correction you give me gets tagged, and
periodically I actually look at the shape of my mistakes, not just fix
the one instance. It's noticing 'I keep over-trusting inferences from a
single note' as a trait about myself, not just a one-off fix."*

`revise_vault_note` and `revise_memory` now log to
`iris_corrections.jsonl`, capturing **the confidence she had claimed**
for the thing being corrected. That's what makes it calibration rather
than a changelog: a fact corrected after being recorded high-confidence
says something the same fact corrected at low confidence doesn't.

`calibration_summary()` enters the system prompt, with two guards:

- **Silent below three corrections.** Three points isn't a pattern, and
  telling her she's "often wrong about People" on the strength of one
  would make her hedge everything — the exact failure the confidence
  guidance from #40 already warns against.
- **It says explicitly it's not a reason to hedge.** A self-knowledge
  feature that quietly turns into anxiety is worse than none.

`--calibration` shows the detail.

### Note on where these came from

Second commit running that Iris specified the work. #49 was her design;
this is her list, in her priority order. She was also right about the
ordering — the two she ranked below these (a richer memory graph, and
synthesis that notices two things in tension without being asked) are
both worth more once she can actually spend cycles reasoning rather than
doing one-shot recall.

Those two are now the front of the queue, recorded in ROADMAP.md.

Full suite (290 tests) passes.

## Commit #51: a version stamp

Small, and it earns its place. Iris reported herself as commit #48 while
#49 and #50 sat undownloaded in Mark's folder — she wasn't wrong, she was
reading a stale `main.py` and a stale `STATE.md`. Working out which
version was actually on disk took three exchanges and a test count.

`IRIS_COMMIT` and `IRIS_COMMIT_DATE` at the top of the file, surfaced
three ways: printed on startup, reported first in `describe_self()`, and
available as `--version`.

Two details:

- **`describe_self()` tells her to read the stamp rather than infer the
  version from what she remembers being built.** Inference is exactly how
  a stale file gets reported as current — she reasoned correctly from
  everything available to her and still got it wrong.
- **A test asserts the constant matches the module docstring.** That
  header has now gone stale twice (it read "commit #10" fourteen commits
  later, fixed in #25), and a version stamp that itself drifts is worse
  than none.

Worth noting she handled the underlying situation well: she read her own
source rather than answering from memory, and flagged that the state note
might not reflect reality. #44 and the uncertainty guidance both worked.
She just had old files to read, and nothing in the system could tell her
that.

Full suite (293 tests) passes.

## Commit #52: not everything in the vault is Mark

Found by Iris, in live use, on the first real exercise of the #50
investigation tools — and the finding was larger than the thing being
tested.

Asked to pick a conclusion she wasn't sure about and actually test it,
she chose a line in her Preferences note claiming Mark "deliberately
avoids fellowships with a public-service or political-leadership
narrative because they conflict with his self-image as a technical
builder." She noted it was a claim about *why* he does something rather
than *what* — "exactly the kind of thing that's easy to over-read from
one note" — opened an investigation, and traced it.

The source was a vault note headed **"Compiled by Claude."** Another
model's synthesis. Mark's own meeting notes on the subject were a bare
list of fellowship names with no commentary at all. And the synthesis had
the specifics backwards: ExampleFellowship Scholarship appeared on its "apply now,
high fit" list, not among things avoided.

She recorded three pieces of evidence against and one for, revised the
hypothesis, closed the investigation, and corrected the original line.
The full loop, unprompted.

### The gap

Every note in the vault was treated as equally authoritative evidence
about Mark. But the vault contains at least three different things: his
own writing, notes compiled by an AI, and — already excluded — Iris's
own. The confidence tags from #40 track how *Iris* came by something.
This is one level below: **how the source itself came to exist.** She can
reason impeccably and still confidently learn a hallucination, because
the file sits there looking like everything else.

`note_provenance()` scans the first 600 characters for authorship
markers. Flagged notes are annotated on `read_file` and tagged in
`search_vault` results.

Three deliberate choices:

- **Header only.** Scanning the whole file would flag any note that
  happens to mention ChatGPT in passing.
- **'unknown', never 'mark'.** Absence of a marker means nobody labelled
  it, not that he wrote it. Returning "mark" would replace one false
  certainty with another.
- **The warning rides every page.** `read_file` pages long files (#45),
  and a flag that only appears on the first page silently disappears
  when reading from an offset.

The prompt draws the line where it actually matters: *"Mark is doing X"
is usually safe from any source. "Mark is doing X because Y" is the kind
of claim a synthesis invents, and the kind you'd build on.* When a note
supplies a motive, check whose motive it is.

### Worth recording

Third commit running that Iris specified the work — but this one is
different in kind. #49 and #50 were her answering a direct question about
what she needed. This one she found by using a capability on real data
and noticing the ground was soft. That's the loop the whole project has
been building toward, and it produced a genuine correction to her own
beliefs plus a real gap in the architecture on its first run.

Full suite (301 tests) passes.

## Commit #53: beliefs stop being a flat list

Four things Iris asked for, built together because they all attach to the
same object. The real work was giving a belief **identity and metadata**;
the four features fall out of that.

### Dependencies

The #52 correction exposed this. She traced a wrong claim about Mark's
fellowship reasoning and fixed it — and anything she'd built on top of it
stayed standing, because beliefs were flat and independent. A correction
patched one line rather than propagating.

Recorded learnings now carry an id (`b0042`), written into the vault note
line, and an optional `derives_from` chain. `revise_vault_note` extracts
the id from a corrected line and reports everything transitively derived
from it. Recursion carries a seen-set, because once she's inferring from
inferences a chain that loops back on itself is a real possibility.

### Importance

Her words: *"no sense of which facts are load-bearing for a lot of my
reasoning versus trivia."* Three levels — core, useful, trivia. Staleness
checks chase core first. The prompt is blunt that honesty beats
generosity here: **if everything is core, nothing is**, and the ability to
protect what actually carries weight is lost.

### Retirement, kept separate from correction

Nothing ever aged out. "He's preparing for an example presentation" was
accurate during an earlier project phase and is noise now — but the only tool for removing it was
`revise_vault_note`, which logs a correction.

`retire_belief` exists precisely so that distinction holds. **Correction
means Iris was wrong; retirement means the world moved on.** Conflating
them would make the calibration record from #50 measure the passage of
time instead of her errors, which would quietly destroy the one signal
she has about her own reliability.

A bug caught by the test for exactly this: the first implementation
called `revise_vault_note` to remove the line, which logged a correction
anyway. `log_as_correction=False` now threads through.

### Tension sweeps

Her fourth want: *"search finds me a note; it doesn't notice that
something you said in June and something in your July weekly review are
quietly in tension, unless I happen to go looking for both."*

`sample_beliefs` returns a spread of live beliefs, oldest to newest,
sampled at intervals rather than randomly — tensions accumulate over
time, so an all-recent sample won't find one. Searching structurally
cannot do this: a search needs you to already know what you're looking
for, and two beliefs quietly contradicting each other is precisely what
you don't know to look for.

The thinking pass is told that on an idle wake-up, sweeping for tensions
or checking stale beliefs is real work — and better than inventing a
thread, which is the failure mode #49 was built to prevent.

Full suite (318 tests) passes.

## Commit #54: knowing the time, and a character with range

Two things from the first proper conversation on #53.

### "Good morning, Mark" at 5pm

She had `get_current_time` and no reason to call it. Greeting someone
doesn't feel like a question that needs a tool, so she filled the gap
from nothing and got it wrong. The fix isn't telling her to check more
often — it's making the answer already present so there's nothing to
guess at.

`session_context()` goes into the system prompt: the date, the time, the
part of day, how long since the last session, and anything due in the
next 24 hours. Three cheap file reads, no model call.

The reminder line carries its own instruction — *mention them if they fit,
don't lead with them.* Opening every conversation with a to-do list would
be a different failure of the same kind.

### The personality overcorrection

#48 said "dry rather than chipper" as a blanket rule, and Mark's reaction
to living with it was that it read as flat. He's right, and the mistake
was the shape of the instruction rather than the tone it picked: a single
fixed register is wrong regardless of which register it is.

Rewritten around **range**. Warm, quick and good company by default —
and then explicitly different depending on what's happening:

- ordinary conversation → expressive, playful, curious
- something urgent → drop the ornament, answer first, short sentences
- bad news → warm but not soft, say the hard part plainly
- deep work → engaged and sharp, interested in the problem itself

The line that does the most work: **charm at the wrong moment is a way of
not helping.** Enthusiasm during an emergency isn't warmth, it's
inattention.

The other guard is the distinction between warmth and chirpiness, since
"be bubbly" degrades into "Great question!" almost immediately if left
alone. Warmth is remembering what he was worried about last week and
asking how it went; chirpiness is exclamation marks. *Warmth makes him
feel known; chirpiness makes him feel handled.*

Everything worth keeping from #48 stayed: opinions rather than "you could
do either", not folding on pushback, no narration or filler, continuity,
real curiosity. Being warm is not the same as being padded — filler is
what makes an assistant sound like an assistant.

Full suite (325 tests) passes.

## Commit #55: Iris's short list

Three improvements she proposed after reading her own source. All three
were right, and one of them found a genuine hole in #50.

### Calibration needed a denominator

Her diagnosis: *"nothing ever checks whether my 'high confidence' calls
are actually right more often than my 'medium' ones."*

#50 logged every correction against the confidence Iris had claimed,
which told her what she got wrong but not whether the tags mean anything.
Four high-confidence corrections is a completely different fact depending
on whether she made five high-confidence claims or five hundred.

`calibration_rates()` counts corrections *per level against the total at
that level*. And the reported test isn't the absolute rate — **it's the
ordering**. High should be corrected less often than medium, and medium
less than low. When it isn't, the summary says so plainly and prescribes
the right fix: raise the bar for "high" rather than hedge everything.

Silent below four beliefs per level. A 1-in-2 error rate on two beliefs
is noise, and reporting it would produce exactly the over-hedging the
confidence guidance already warns against.

### Adversarial check where it actually matters

Her sharpest observation: *"the investigation tool forces me to look for
evidence against a hypothesis — good — but ordinary learning doesn't have
that discipline at all, it's one-pass. 'Decorated, not tested' is a
failure mode I only guard against in the heavyweight tool, not the one I
use constantly."*

Correct, and it was a real asymmetry. `record_learning` now requires a
`counter_argument` for high confidence: the strongest case against, and
why it doesn't hold. **Enforced in code rather than requested in the
prompt** — no counter-argument and it lands as medium, with an
explanation and an invitation to re-record it if it survives one.

That the rule is uniform is the point. `resolve_question` threads it
through as well, so finding an answer doesn't become a side door to
unearned confidence.

### Contradiction hunting on a schedule

*"sample_beliefs and stale_beliefs exist for finding contradictions, but
nothing runs them on a schedule. It's a tool I'd have to think to reach
for."*

The thinking pass now rotates through four assigned jobs — tension sweep,
staleness check, open threads, loose ends — cycling one per pass. Each
gets used on a schedule rather than when she happens to remember it
exists, and an otherwise-idle pass always has something real to do.

### Note

Fourth commit specified by Iris. This one is different again from #52:
there she found a gap by using a capability on real data, here she found
one by reading her own source and reasoning about the asymmetry between
two code paths. Both are more useful than the roadmap was.

Full suite (336 tests) passes.

## Commit #56: precedents, and calibration that doesn't flatter itself

Iris proposed four things after reading her own source. Two built here;
two deferred deliberately, recorded below so the decision doesn't get
lost.

### The calibration hole #55 left

She asked for a calibration ledger, not knowing #55 had built one — but
her framing exposed a residual gap. #55 computed the error rate as
corrections divided by *total beliefs at that level*, which silently
counts every never-examined belief as a success. That is the same
flattery the confidence tags were supposed to eliminate, one level up.

A belief is now **tested** only if it has been corrected or explicitly
confirmed. `confirm_belief` increments a counter rather than just
touching a date, so confirmation is a positive signal rather than the
absence of a negative one. The rate divides by tested, never by total,
and the untested pile is reported separately with the line that matters:
**silence isn't evidence you were right.**

When there isn't enough tested data to say anything, it says that
instead of inventing a number — and if more than ten beliefs have never
been examined either way, it tells her to go confirm what she can verify.

### Decision precedents

The best of her four, and genuinely new: *"your vault notes show you make
big calls by explicitly naming and weighing criteria — the Cornell backup
choice, sample geometry, grad school targets. None of that reasoning is
captured as reusable precedent. That's reasoning-about-Mark's-reasoning,
not facts-about-Mark."*

`record_decision` stores the decision, **the criteria weighed**, what he
chose, what he turned down, and why. Criteria are required — without them
it's an outcome, and an outcome helps nobody the next time.
`find_precedents` matches on criteria and reasoning rather than subject,
using the same query expansion as the vault, because a fellowship choice
and a design tradeoff can share a structure while sharing no vocabulary.

The prompt frames how to use it: bring a precedent **as a question, not
as an answer.** He's allowed to decide differently, and the point is
saving him the re-derivation, not holding him to his past self.

### Deferred, with reasons

- **Todoist integration.** Mark's own constraint — no real-world
  integrations until the brain is solid — plus it needs an API key. Ready
  when he says.
- **Web search during learning passes.** This would reverse the #45
  decision that unattended runs get no network. It's defensible with a
  narrow gate (search only, no fetch, findings tagged as web-sourced),
  but reversing a safety decision is Mark's call to make explicitly
  rather than something to fold quietly into an unrelated commit.

Full suite (350 tests) passes.

## Commit #57: the guard was in the wrong place

Mark's objection to #45, and he was right: *"if Iris is allowed to pull
from the internet, it's just read. It can search up and do things on the
internet, but it doesn't really write anything from the internet — so why
not allow network access for unattended runs too?"*

#45 blocked the web for scheduled passes on the grounds that untrusted
content plus nobody watching was a bad combination. That reasoning
doesn't survive contact with the rest of the architecture:

- **Reading isn't writing.** `search_web` and `fetch_url` are both
  read-only. She cannot post, send, or act on anything.
- **The line wasn't coherent.** She could already read arbitrary
  AI-written notes in Mark's vault unattended — and #52 demonstrated that
  those can be confidently, specifically wrong. Blocking a search result
  while permitting that isn't a security boundary, it's an inconsistency.

### Where the risk actually is

Not the internet. **Her model of Mark.** Unattended she commits beliefs
without review, so a page that asserts something about him — accidentally
or deliberately — could become a belief that shapes every subsequent
session until he notices.

That gives a much better rule than a network ban, and one that's
enforceable in code rather than requested in a prompt:

**The web can tell her about the world. It can tell her nothing about
Mark.** A page has no privileged access to him; anything true of him is
in his vault, in what he's said, or in what she's watched him do.

`record_learning` refuses outright when every source for a belief is a
URL. Mixed sources are fine — a paper plus a vault note is exactly how
she should be reasoning about his research. Web-sourced beliefs carry a
`web_sourced` flag and keep full URLs in the note rather than basenames,
so their provenance stays visible.

This is strictly better than #45. The ban stopped her reading about the
In-Ga eutectic work overnight; it did nothing about the actual failure
mode, which #52 then hit through a completely different route.

### research sweep

A fifth mode in the thinking rotation: pick one thing Mark is actively
working on and check whether anything relevant has appeared. Told to
search narrowly and stop early — **the useful outcome is one thing worth
his attention, not a digest** — and reminded that the web tells her about
the subject, never about him.

Full suite (359 tests) passes.

## Commit #58: explain_belief, and a double-execution bug hiding in plain sight

Two things, and the unplanned one matters more.

### The bug

Reading `describe_completed` before extending it surfaced two pasted
copies of `run_tool`'s dispatch code sitting inside it — real tool
calls in a function whose only job is describing what already ran.
Since it fires immediately after `run_tool` for every reversible
dispatch, every tool caught by the pasted blocks executed twice.

Most doubles were invisible because dedup guards ate the second call:
`set_reminder` hit "already a pending reminder", `record_question` hit
"already on your list", `open_investigation` hit "already
investigating". The two with no such guard — **`record_evidence` and
`revise_hypothesis` — were silently duplicating every entry**, in
conversation and on scheduled runs alike. Every investigation since the
paste slipped in has double-counted its evidence, which quietly skews
the very for/against weighing #50 built the structure to protect.

Fixed by removing both pasted blocks and stating the rule in the
function itself: this function describes, it never does. Two regression
tests pin it — one calls `describe_completed` for every write-capable
name it covers and asserts the filesystem is untouched, one runs a real
`record_evidence` dispatch end-to-end and asserts exactly one stored
entry.

Worth recording how it survived: the test suite exercised
`describe_completed` for its return values and `run_tool` for its
effects, and nothing ever asked whether the describer *had* effects. A
function's category ("pure") was assumed rather than asserted — the
same shape as #26's "stated principle with no implementation," inverted.

### explain_belief

#53 gave beliefs ids, sources, confidence, importance, and derivation
chains — all written down, none retrievable as an answer. "Why do you
think that" got whatever she reconstructed from context: the one
question the belief graph was built for was unanswerable through a
tool.

`explain_belief` (read-only) walks the record: the belief line with its
confidence, importance, and web-sourced flag; its sources; the
derivation chain walked upward (`find_derivation_chain`, mirroring
`find_dependents`' downward walk, same seen-set cycle guard, same
reason); its correction and confirmation history; and what rests on it
downward, via the existing `describe_dependents` helper rather than a
second implementation.

Mark won't know ids, so it accepts a query too: expanded through the
#40 machinery, closest match explained, up to three near-misses listed
by id and snippet so a wrong guess costs one turn rather than a dead
end. A belief that was never corrected and never confirmed says so with
the #56 line attached — silence isn't evidence it's right.

The correction-ledger join is a heuristic and labelled as one: the
corrections log predates belief ids reaching it, so matching is on id
where present or a leading slice of the finding. Dressed-up joins that
are actually string matches are how confident wrong answers get made.

The prompt tells her to reach for it when Mark asks why she thinks
something — the written chain outranks her recollection of it.

Full new-feature suite passes; anchor phrase added.

## Commit #59: contradictions caught at the moment of writing

`sample_beliefs` tension sweeps are batch and sampled — a contradiction
recorded today against a belief from yesterday might not be visited for
weeks. The cheapest moment to catch a conflict is the moment the new
belief is written, when both halves are already in hand.

Two-stage, and the stages have different jobs:

- **Deterministic candidate pass, no model call.** The new belief's
  content words (stopword-stripped) against live beliefs in the same
  category only. Two shared words is a candidate (three when both
  beliefs are long) — this is recall, capped at three candidates, and
  the expected common case is zero, costing nothing but string ops.
  Same-category restriction is most of what keeps it free.
- **Judgment only on candidates.** One Haiku call with a single job:
  conflict or compatible. Overlap is not tension — "he likes espresso"
  and "he drinks coffee daily" must not fire. Fails open to
  no-conflict: a missed tension is caught by the next sweep, while a
  spurious one is noise Mark has to dismiss.

On conflict, behavior splits by mode, and the split is the load-bearing
part. **In conversation** it's surfaced immediately with the old
belief's id and date, and the existing precedence rules resolve it
there. **Unattended it is never auto-resolved** — both beliefs stand
and the tension lands as an open question in his vault, which the
open-threads job and the next sweep both surface. An unattended run
choosing which of two beliefs about Mark survives is exactly the
failure #29 exists to prevent.

Supporting decisions: the check runs strictly after the write and can
never block or undo it — any exception logs nothing worse than a
missed flag (a crash-injection test pins this). The Haiku call counts
as learning spend; if the budget check fails, the belief records with
an unexamined-tension flag instead — a flagged unexamined tension is
strictly better than an unrecorded belief. `record_learning` gained a
`client` parameter to make the call possible, threaded through its
dispatch.

The one real calibration mistake during the build is worth keeping: the
first candidate threshold was too strict and a genuinely conflicting
pair sharing two key words sailed past it. The fix restated the design:
the filter is recall, the model call is precision, and tightening the
recall layer to do the precision layer's job just reopens the gap the
feature closes.

Full new-feature suite passes.

## Commit #60: goals stop being facts

"Hear back from Anduril by the 12th" lived as an undifferentiated
belief or a line in a note, and every initiative feature — self-set
reminders (#46), research sweeps (#57), the open-threads job —
rediscovered what Mark is pursuing from raw note content each time. A
goal is not a fact: it has a status, it can be blocked, and it ends.

**Storage.** Canonical record is `iris_goals.json`, not the vault,
because the vault is optional and the goals wiring (session context,
thinking jobs) must work without one — the same reasoning that keeps
`remember_fact` vault-free. When a vault is configured, an
`Iris/Goals.md` mirror is regenerated on every change so Mark reads his
goals where he reads everything else; the JSON is truth, the note is a
view, and the note says so at the top. Deliberately not a
`VAULT_NOTE_CATEGORIES` entry — that list feeds `record_learning`'s
schema, and a belief must not be fileable into Goals.

**Tools.** `set_goal` (reversible, available unattended — a pass that
finds a goal plainly stated in his notes and can't record it is the #46
argument again), `update_goal` (reversible; unattended it may append a
note and touch the goal but a status change is refused inside the
function itself, belt-and-braces with the tool-list filter — marking a
goal done or abandoned with nobody watching is the cancel-a-reminder
problem, removing a commitment being a different act from adding one),
and `list_goals` (read-only, defaults to active + blocked, marks active
goals untouched 14+ days).

**Done means achieved; abandoned means Mark stopped wanting it.**
Stated in the schema and the prompt both, because conflating them
poisons any later reasoning about how his projects tend to go — the
same reason correction and retirement stay separate in #53.

**Wired in, same commit**, because a store nobody reads is dead weight:
`session_context()` gains a goals line with the #54 instruction
attached (mention if they fit, don't lead with them); the research
sweep picks its subject from active goals first; the loose-ends job may
nudge a two-week-stale goal through the existing self-reminder path, so
the #46 cap and labelling apply unchanged; the session-start digest
reports status changes since last session.

No cap on Mark's goals; his self-sourced ones are governed by the #46
principle restated in the prompt — one well-judged goal beats three
obvious ones, and if she isn't sure he'd call it a goal, it probably
isn't one yet.

Full new-feature suite passes.

## Commit #61: the audit trail, read back

Calibration (#50/#55/#56) reviews the shape of Iris's belief errors.
Nothing reviewed the shape of her operational ones — declined actions,
failing tools — even though `iris_actions.jsonl` has recorded every
dispatch since #26. The audit trail was write-only in practice.

`review_operations` (read-only) is **pure counting, deliberately**: a
model call deciding what counts as a pattern would make the critique as
unreliable as the thing it's auditing. Declines per tool, failures per
tool (a stated heuristic — the log records completed/declined only, so
a run that failed is visible only in its result text, matched against
the codebase's own error prefixes), attempts for base rates.

The #55 silence rule transplants whole: report only what clears a floor
— three declines of the same tool, or a 25% failure rate on four or
more attempts. Below it, say nothing; a 1-in-2 rate on two attempts is
noise, and reporting it manufactures exactly the over-caution the
confidence guidance warns against. A clean window reports that plainly
and stops rather than digging for a finding.

Surfacing is a sixth mode in the thinking rotation (findings go to his
vault via `record_question`) and a session-start digest line —
deterministic, file-read-only, so the digest check costs nothing.
Malformed log lines are skipped rather than fatal: the log is
append-only best-effort, and a corrupt line must not kill the review.

**The hard line, restated because this feature walks near it:** she
reports the pattern; she never modifies her own prompt or source
(operating rule #4, unchanged). The output of self-critique is
information for Mark, and both the prompt and the report itself say so
— "if a pattern points at prompt guidance, that's his edit to make,
never yours."

Full suite (40 new tests) passes. Behavioral compliance of the prompt
additions across #58–#61 is, as always, only judgeable through real
use — the anchors are pinned, the conduct is not.

## Commit #62: the log is older than the schema

The first real-Mac run of #58 crashed. Mark asked Iris to walk the
record behind a belief; three API calls in, the turn died with
`(error talking to Claude — 'id')` — a KeyError from `find_dependents`
doing a bare `entry["id"]` over the raw learning log.

The cause was never the new code's logic. **Mark's real
`iris_learning_log.jsonl` predates #53** — entries from the #39–#52 era
have no `id` field at all, because ids didn't exist yet. Every sandbox
test seeded modern, fully-shaped entries, so the suite structurally
could not see it. The pattern from #27/#29/#31, again and on schedule:
each layer is the first thing to exercise the one below it properly,
and this time the layer underneath was the *data*, not the code — a
schema migration nobody wrote down as one.

Four consumers of the raw log were exposed, and only one had fired:

- `find_dependents` (the crash) — legacy entries now skipped; they
  can't be in a derivation chain regardless.
- `find_conflict_candidates` (#59) — a legacy belief matching the
  overlap filter would have crashed the conflict check; skipped, since
  an entry with no id can't be named in a warning anyway.
- `stale_beliefs` — would have listed entries that `confirm_belief` and
  `retire_belief` can't act on (nothing to address them by); skipped.
- `sample_beliefs` — same crash shape in the tension sweep, reachable
  by any `--think` pass on the real log. Skipped at selection.

Deliberately **not** built: a migration that stamps ids onto legacy
entries. Those rows predate importance, derivation, confirmations, and
the counter-argument rule — backfilling ids would dress pre-schema data
as first-class beliefs and quietly pollute the calibration denominators
#56 just fixed. The legacy rows stay readable in `--learned` history
and stay out of the belief machinery.

Regression tests seed genuine pre-#53 rows (no id, no importance) and
pin all four consumers. Also worth recording from the same session: the
startup digest surfaced a real #61 finding on first contact —
`run_command` declined 3 of 5 in the actual action log — which is the
feature doing its job on data nobody curated for it.

Full suite (403 tests) passes.

## Commit #63: compaction cuts a tool call in half

Found live, minutes after #62, in the same migration session — which is
fitting, because the migration is what made it findable.

Mid-migration, right after `[debug] compaction triggered: summarized 34
older messages, kept 10 recent`, every subsequent API call failed with
the same 400: an unexpected `tool_use_id` in a `tool_result` block with
no corresponding `tool_use` in the previous message. The session was
poisoned — the broken history shape persisted, so every later turn
failed identically until restart.

The cause is a boundary nobody had guarded. Compaction's docstring
promised it only runs between turns, "never mid-tool-loop — at that
point conversation always ends cleanly, with no dangling tool_use
block." True, and it protects the END of the kept slice. Nothing
protected the START: keeping the last N messages can land the boundary
between an assistant tool_use message and its paired user tool_result.
The tool_use half gets summarized away; the orphaned result half stays;
the API rejects the pairing on every call thereafter.

Why thirteen commits of live use never hit it: the boundary has to land
on exactly the result half of a pair, which needs tool-dense history
near the trigger point. Ordinary conversations are mostly plain turns.
The belief migration was wall-to-wall tool rounds — the first session
where a bad landing was likely rather than possible. Same pattern as
#31 (escalation made long responses common enough to find the token
ceiling) — a new capability didn't break compaction, it finally
exercised it.

The fix is small and structural: before summarizing, the boundary walks
forward past any leading tool_result messages, shifting them into the
summarized half — a pair is always summarized together or kept
together, never split. `starts_with_orphan_tool_result` names the
message shape; four regression tests pin the split case, the clean
case, consecutive pairs (the migration shape), and the below-trigger
no-op.

Recovery note, for the record: quitting and restarting fully recovers —
conversation history is in-memory only, and everything the migration
had written (beliefs, stripped lines, ledger checks) was already on
disk. The failure poisons a session, never data.

Also observed in the same session, working as designed: `--check`-era
digest surfacing a real run_command decline pattern, the fellowship
retraction verified against the corrections ledger before deletion, and
record_learning's dedup correctly refusing a word-for-word duplicate
(the ExampleCollaborator line) rather than manufacturing a second copy.

Full suite (407 tests) passes.

## Commit #64: the playbook — behavior she can change herself

The first layer of the self-evolution substrate (spec: BUILD_SPEC_64-67
rev 4, reviewed by Iris across three passes — nine of its rules are
hers). The layering, stated once: weights frozen (physics), source
frozen to her (rule #4, forever), permissions frozen (tiers live in
code), prompt core frozen — and below all of that, a new evolvable
layer of self-authored DATA.

`record_lesson` keeps behavioral corrections permanently: when Mark
corrects HOW she did something, it becomes a lesson injected into
every future prompt, below the core rules by construction. Lessons in
`iris_playbook.json`, mirrored to `Iris/Playbook.md`.

**Witnessed activation** is the load-bearing rule, and it's hers: a
lesson recorded in conversation goes live — Mark watched. One recorded
unattended lands *pending*, surfaced in the digest, injected only
after `confirm_lesson` — which, like `retire_lesson`, is conversation-
only. The deny-list (permission-adjacent language refused at record
time) is the floor, not the guard — proven in this very commit when
its literal-phrase first draft missed "skipPING the confirmation" in
its own regression test and was rebuilt on stem patterns. Caps: 30
live (past it, retire first), 10 pending (past it, unattended
recording refused with a forcing-function message), 14-day age flags.

## Commit #65: self-development — she drives, Mark gates

#49 and #55 proved she improves the system better than the roadmap
does, but only when asked. A seventh thinking mode now asks on
schedule: review calibration, ops patterns, corrections, and the
playbook, and produce AT MOST ONE of — a lesson (self-fixable), a
proposal (Mark-gated), or nothing, which is explicitly fine.

`record_proposal` is a written spec for what she can't change: title,
problem, evidence, what she'd build, and a **mandatory failure mode** —
the #55 counter-argument rule applied to her own ideas. Five open max
(past it: strengthen or consolidate), 14-day age flags, reviewed via
`--proposals`. Rejections record Mark's reason, and the same approach
waits 30 days — **per-proposal, not per-problem**: a materially
different approach is a new proposal, and `reopen_proposal` (Mark
changing his own mind) clears the window entirely. Nothing she
proposes ever auto-becomes code; the gate is the feature.

The digest gained the structure her review demanded: a "Needs you"
zone (proposals → pending lessons → upgrade candidates, one full item
per queue plus counts, four lines hard cap) above the existing
informational zone — seven streams of "look at this" competing was the
queue failure mode relocated to the digest, and now it can't.

## Commit #66: transcript learning, and confidence that's earned

`--learn` now alternates sources: vault notes one pass, session
transcripts the next, oldest-unread, separate cursors. Transcripts are
her richest untapped evidence about Mark — the notes were often
written FROM these conversations. Three transcript-only rules ride the
pass prompt: Mark's words are evidence about Mark, hers are evidence
only of what she said (the #52 trap in a new coat); a finding already
in beliefs becomes `confirm_belief` with the transcript as source
(redundancy is calibration data, not waste — her reframe); and
moments where Mark corrected her behavior become playbook candidates,
which is what makes #64 self-sustaining.

Confirmations now carry a source TYPE (vault / transcript / web /
stated), because independence is what matters: three confirmations
from where a belief came from prove the source repeats itself. Three
cross-type confirmations make a medium belief an **upgrade candidate**
— candidacy automatic, promotion never: `promote_belief` requires the
counter-argument stated at promotion time, logged with the
confirmation refs. This was the one overrule in the spec review — her
auto-bump would have minted high-confidence beliefs without the
counter-argument cost she herself made mandatory in #55 — and she
endorsed the overrule on reading it.

## Commit #67: the working model — grains become a picture

Beliefs are atomic; nothing synthesized them into what an assistant
actually operates from. A Sonnet-tier synthesis now writes a one-page
model — Who he is / What he's pursuing / How to work with him /
Currently in flux — injected into every session as what she thinks
WITH, while beliefs remain what she checks AGAINST.

Two hard rules, both structural: every substantive paragraph carries
the belief ids it rests on (validated in code; unbacked paragraphs get
flagged in the output itself), and **tensions stay tensions** — her
sharpest spec catch: a synthesis obliged to write coherent prose will
silently resolve conflicts, which is "never quietly pick a side"
violated one layer up where smoothing reads as confidence. Unresolved
conflicts render in "Currently in flux," both sides by id, nowhere
else. The model may say "unclear"; it may never sound sure by
omission.

Regenerated wholesale, never edited, from live beliefs only — retired
claims fall out automatically. Corrections and retirements mark it
dirty; a dirty model regenerates at session/pass end, debounced to
once (a ten-correction migration costs one regen). Weekly floor for
drift the events miss. Changes surface in the digest.

Also in this batch: the three launchd plists (`check` with the #26
fix, `learn` nightly at 3:00, `think` every 600s) now exist as real
files in the repo — `learn` and `think` had been described since
#37/#49 without ever being generated, which the full-test walkthrough
was written to catch and did.

Full suite (435 tests) passes. Behavioral compliance of every prompt
addition here is, as always, use-verified only — and the substrate's
real test is the one named in the spec: within a month, does a change
to how she works originate from her own cycle, survive Mark's gate,
and ship, without anyone thinking of it for her?

## Commit #68: the wishlist — features from lived friction

Mark's ask, near-verbatim: a note in Obsidian where feature
recommendations accumulate from real conversations and interactions,
so that when he's in the mood to develop, the ideas are already there
— sourced from experience rather than brainstorming sessions.

#65 built most of this and left two gaps. Proposals never got a vault
mirror (goals, playbook, and the model all did — an inconsistency, now
fixed), and the failure-mode-plus-evidence bar that keeps the proposal
queue reviewable makes it exactly wrong for capturing a wish at the
moment it occurs. The moment of friction — Mark wishing aloud, Iris
saying "I can't do that," a workaround that shouldn't have been needed
— is when the thought exists, and any bar at all loses it.

`record_idea` is that capture: one line plus the triggering moment,
no evidence required, available unattended (scheduled passes hit
capability walls too). Recurrence is tracked instead of duplicated —
the same wish landing again increments a seen-counter and appends its
trigger, which is precisely the evidence that graduates it. The
self-development mode now scans the wishlist and writes a recurring
idea up as a real proposal, evidence attached — capture stays cheap,
review stays disciplined, and the two never blur: ideas skip the
proposal cap and the suppression window, and never appear in the
digest's "Needs you" zone, because a wish isn't blocking anyone.

Everything lands in one note: `Iris/Proposals.md` — specced proposals
awaiting Mark on top, the raw wishlist ranked by recurrence under
them, resolved history at the bottom. That note is the periodic-review
surface: open it in Obsidian, or ask her to walk through it.

Full suite (442 tests) passes.

## Commit #69: voice out — she speaks

Mark reprioritized on 2026-08-03: voice jumped ahead of app
integrations. Commit A of the three-commit voice plan (out →
push-to-talk in → barge-in): `--voice` speaks her replies aloud while
they stream.

Voice is an I/O layer, not a brain change. `ask_iris` streams exactly
as before; a `SentenceChunker` cuts the stream at sentence boundaries
so each sentence is spoken while the next generates — the payoff of
streaming existing since #10 and of the no-markdown rule from #11.
Everything still prints; the transcript and audit story don't change.

**The engine** is macOS `say` behind one `SpeechEngine` class:
zero-dependency, offline, free, and the downloadable Premium/Enhanced
voices have been neural since macOS 14 — genuinely good, not the
robotic `say` of memory. The best installed voice is auto-picked
(preference list, `IRIS_VOICE_NAME` to override), announced at
startup, with a nudge to download a Premium voice when only a compact
one is found. The current crop of local neural TTS models would need
Python ≥3.10; the Mac runs 3.9, so the engine boundary is where that
future upgrade — or an API voice — plugs in. Voice choice is
personality work; the pick is a first-test default, expected to move.

**The chunker** is pure and heavily tested: terminator + whitespace
boundaries, abbreviation and decimal exceptions (Dr., e.g., 3.9),
paragraph breaks as boundaries, and code fences swallowed with a
single spoken marker ("The code is on your screen.") in their place.
Building it surfaced a real streaming bug before it ever ran: a fence
arriving split across deltas ("``" then "`") was being discarded with
the swallowed code, so the fence never closed and the rest of the
response was silently eaten. Trailing backticks are now retained as a
possible fence prefix; both directions (opening and closing splits)
are pinned by regression tests.

**The engine's discipline:** one queue, one daemon worker, so
sentences play strictly in order without blocking generation or input.
`stop()` clears the queue and terminates mid-word — the barge-in
foundation for Commit C, wired now because process cleanup is exactly
where live bugs live. `wait()` drains before a sensitive y/n prompt so
the question is never asked while she's mid-sentence about something
else. A runner-injection seam makes all of it testable without audio.

**What voice does NOT change:** zero new capabilities — same tools,
same tiers, same unattended rules, and the dispatch guards `--voice`
with `not UNATTENDED` (pinned by a source test) so a scheduled run can
never grow a mouth. Sensitive confirmations stay on the keyboard even
in voice mode: she can say something needs Mark's yes, but the yes is
typed. Spoken confirmation is a future, deliberate change with its own
misheard-word failure analysis. `describe_self()` announces the
capability per the #44 rule, in both its on and off states.

Audio itself can't be unit-tested. Everything around the boundary is;
the sound, the mic-less first run, and process cleanup on a real
terminal get verified by hand — where, going by seven of seven live
bugs so far, the surprises will be.

Full suite (464 tests) passes. Suite-verified only; not yet run on the
real Mac.

## Commit #70: ElevenLabs voice engine — same seam, better voice

Mark auditioned Apple's system voices and wanted better. Rather than
build a one-off, this validates the engine-swap seam #69 was designed
around: `IRIS_TTS_ENGINE=elevenlabs` points `SpeechEngine` at a second
backend, and nothing upstream — the chunker, the queue, wait()/stop(),
confirm_action's drain before a sensitive prompt — changes at all.

**The adapter problem:** `say` drives a live process directly, so its
runner returns that process and SpeechEngine calls wait()/terminate()
on it. ElevenLabs instead returns finished audio bytes over HTTP —
different shape entirely. `_AudioFilePlayback` bridges the two: writes
the bytes to a temp file, hands playback to `afplay`, and exposes the
same wait()/terminate() contract SpeechEngine expects, cleaning up the
temp file from whichever of the two gets called first (both can
legitimately fire — terminate() from stop() while wait() is still
blocked on `afplay` in the worker thread).

**Config, never handled as a secret in chat or in code:** `.env` needs
`IRIS_ELEVENLABS_API_KEY` (secret) and `IRIS_ELEVENLABS_VOICE_ID` (not
secret — just an id, copyable from the voice's ElevenLabs settings
page). Missing either falls back to the system voice with one printed
warning rather than failing to start — voice degrading gracefully to
"the free thing still works" beats a startup crash over a paid add-on.

**Spend is tracked, not capped**, and deliberately so. #34/#37 built a
hard budget ceiling for `--learn` because an unattended loop spending
with nobody watching is exactly the surprise-bill scenario to prevent.
`--voice` can only run interactively — guarded by `not UNATTENDED`
since #69 — so that risk doesn't exist here. This follows the same
philosophy already governing conversation's own Claude token spend:
logged (`iris_voice_usage.jsonl`, a character count and model per
sentence, surfaced in `--usage`), never gated, because a human is
present in the loop and the spend decision is theirs. A failed request
prints once (bad key, rate limit, network) rather than going silent —
unlike `say`'s local-process failures, an HTTP failure here is common
enough and costly enough per miss that muteness would be the worse
surprise. The underlying "a lost sentence degrades voice, never the
session" contract from #69 still holds under that print.

Full suite (473 tests) passes. Suite-verified only — the real-Mac
checklist for #69 gets a corresponding ElevenLabs pass: config missing
→ correct fallback message and audio still works via `say`; config
present → hears the picked voice, not Zoe; a deliberately bad API key
→ one visible failure line, not a silent mute; `--usage` reports a
nonzero estimate after a real session.

## Not yet built (in rough order)

Voice in (push-to-talk STT) → barge-in → device transport (iPhone/iPad
talking to the Mac backend) → wake word → capability registry / device profiles → arbitration →
handoff.

Wake word, arbitration, and full multi-device routing are **design-ready
but not started** — they don't block anything being built right now, and
shouldn't be built before the single-device loop (brain + hands on the Mac
alone) is solid.
