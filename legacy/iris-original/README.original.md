# Iris

A personal assistant built on Claude's API, running in a terminal on
your Mac. Real tools (files, shell, vault search), permission tiers so
sensitive actions always ask first, durable memory that improves across
sessions, and a first pass at proactivity.

## Setup

1. Install the SDK:
   ```
   pip3 install -r requirements.txt
   ```

2. Configure settings. Two ways, and you can mix them:

   **Quick/one-off** — export in your shell:
   ```
   export ANTHROPIC_API_KEY="your-key-here"
   ```

   **Persistent** — create a `.env` file in this folder:
   ```
   ANTHROPIC_API_KEY=your-key-here
   IRIS_VAULT_PATH=/path/to/your/obsidian/vault
   ```
   A real `export` in your shell always overrides the `.env` file if
   both set the same thing. `.env` is optional — nothing requires it.

   Full list of what's configurable:

   | Variable | Default | What it does |
   |---|---|---|
   | `ANTHROPIC_API_KEY` | *(required)* | Your API key |
   | `IRIS_MAX_TOKENS` | Ceiling on a single response. Default `16384` — high enough that Iris effectively never hits it. Lower it once `--learn` shows what passes actually cost |
| `IRIS_MONTHLY_BUDGET` | Monthly ceiling in dollars on **learning** spend. Conversation is tracked but not capped. Default `50.00` |
| `IRIS_LEARN_DAILY_BUDGET` | Daily burst guard. Defaults to a thirtieth of the monthly budget; set it to override |
| `IRIS_VAULT_PATH` | *(none)* | Obsidian vault folder for `search_vault` |
   | `IRIS_DEBUG` | off | Print routing/cache/compaction internals |
   | `IRIS_COMPACTION_TRIGGER` | 20 | Messages before compaction fires |
   | `IRIS_COMPACTION_KEEP` | 10 | Recent messages kept verbatim after compaction |
   | `IRIS_THINK_MIN_MINUTES` | Minimum gap between real thinking passes. Default `20` |
| `IRIS_THINK_MAX_IDLE_HOURS` | Force a pass after this long with nothing changed. Default `8` |
| `IRIS_WEB` | Set `0` to disable web access entirely. Default on |
| `IRIS_WEB_TIMEOUT` | Seconds before a page fetch gives up. Default `20` |
| `IRIS_MAX_TOOL_OUTPUT` | 4000 | Char cap on what `read_file`/`run_command` return |
   | `IRIS_QUIET_HOURS_START` / `_END` | 22 / 8 | Proactive check quiet hours (24h clock) |
   | `IRIS_LOOKAHEAD_MINUTES` | 30 | How far ahead `--check` looks for upcoming calendar events |
   | `IRIS_LOOKBACK_MINUTES` | 60 | How far back `--check` looks for events already in progress (kept larger than the check interval on purpose — see ARCHITECTURE.md) |
   | `IRIS_CALENDAR_TIMEOUT` | 60 | Seconds to wait for Calendar.app's AppleScript query (it's genuinely slow) |
   | `IRIS_VOICE_NAME` | *(auto)* | Exact voice for `--voice` (see `say -v ?`). Default: best installed Premium/Enhanced voice |
   | `IRIS_VOICE_RATE` | 180 | Speaking rate in words per minute |
   | `IRIS_TTS_ENGINE` | say | `off` disables speech, making `--voice` a no-op |
   | `IRIS_ELEVENLABS_API_KEY` | *(none)* | API key for `IRIS_TTS_ENGINE=elevenlabs`. Secret — `.env` only |
   | `IRIS_ELEVENLABS_VOICE_ID` | *(none)* | Which ElevenLabs voice to speak with |
   | `IRIS_ELEVENLABS_MODEL` | eleven_flash_v2_5 | ElevenLabs model id (Flash is the low-latency conversational one) |

3. Run it:
   ```
   python3 main.py
   ```
   Type `quit` (or `exit`, or Ctrl+C) to leave.

## Other ways to run it

```
python3 main.py --usage
```
Shows total tokens and estimated cost across all sessions, by model. No
API key needed — reads a local log file only.

```
python3 main.py --learn
```
An unattended pass over a slice of your vault — oldest-unread notes
first — that queues what it works out about you. Capped per pass and by
a daily spend ceiling (`IRIS_LEARN_DAILY_BUDGET`, default $0.50).
Nothing is committed; everything waits in the review queue.

To run this nightly, install the second launch agent:
```
cp com.mark.iris.learn.plist ~/Library/LaunchAgents/
launchctl unload ~/Library/LaunchAgents/com.mark.iris.learn.plist 2>/dev/null
launchctl load ~/Library/LaunchAgents/com.mark.iris.learn.plist
launchctl list | grep iris
```
It runs at 3am, or on wake if the Mac was asleep. Findings go straight
into her notes tagged as inferred; you'll see a digest next time you
start a session.

```
python3 main.py --think
```
One step of the continuing thread. Checks cheaply whether anything
changed and exits without an API call if nothing did. Install
`com.mark.iris.think.plist` to run it every ten minutes.

```
python3 main.py --voice
```
Voice mode: her replies are spoken aloud as they stream, sentence by
sentence, while still printing to the terminal as usual. Default engine
is macOS's built-in speech — for the good neural voices, download one
first under System Settings → Accessibility → Read & Speak → System
voice (Zoe (Premium) or similar); Iris auto-picks the best one
installed and says which at startup. You still type; speech input is
the next commit. Sensitive confirmations stay typed y/n even in voice
mode.

**Higher-quality voice via ElevenLabs** — swap engines with:
```
IRIS_TTS_ENGINE=elevenlabs
IRIS_ELEVENLABS_API_KEY=your-key-here
IRIS_ELEVENLABS_VOICE_ID=the-voice-id-you-picked
```
in `.env`. Find a voice you like at elevenlabs.io, then copy its Voice
ID from the voice's settings page (not a secret — safe to note down
anywhere). Get an API key from your ElevenLabs account settings — that
one IS a secret, put it directly in `.env`, never share it in chat or
commit it. If either variable is missing, Iris falls back to the
system voice with a printed warning rather than failing to start.
Costs real money per character spoken (`--usage` shows an estimate of
this month's spend) — tracked, not capped, same as conversation tokens:
a human is present in voice mode, so watching spend is your call, not
something Iris enforces on herself.

```
python3 main.py --version
```
Which commit is actually on disk. Also printed every time she starts, so
you never have to wonder whether a download landed.

```
python3 main.py --decisions
```
How you've made past calls — the criteria, not just the outcomes.

```
python3 main.py --beliefs
python3 main.py --stale
```
What she believes, with ids and importance — and which of it she hasn't
confirmed in months.

```
python3 main.py --calibration
```
Where she's actually been wrong, and whether her confidence tags have
been earning their keep.

```
python3 main.py --learned
```
Everything Iris has worked out on her own, with the notes it came from.

```
python3 main.py --backups
```
Lists every rollback point Iris has taken, newest first, so "reversible"
is something you can check rather than take on faith.

```
python3 main.py --actions
```
Prints the recent action log — every tool Iris ran, its permission tier,
its arguments, and whether it completed or you declined it. Like
`--usage`, reads a local file only, no API key needed.

```
python3 main.py --check
```
One-shot proactive check: looks at your calendar for anything coming up
soon and sends a native notification if so, skipping anything already
flagged and respecting quiet hours. No API key needed — fully
deterministic, no LLM call involved. See `com.mark.iris.check.plist` to
run this automatically on a schedule via `launchd`:
```
cp com.mark.iris.check.plist ~/Library/LaunchAgents/
launchctl load ~/Library/LaunchAgents/com.mark.iris.check.plist
```
Check `which python3` matches the path in the plist first, and adjust
if not. The plist sets `WorkingDirectory` to the project folder — don't
remove it. Iris resolves her data files relative to the working
directory, so without it a scheduled check writes its dedup state
somewhere else and re-notifies the same event every interval.

## Running the tests

```
pip3 install -r requirements-dev.txt
pytest test_main.py -v
```
473 tests, no API key required — everything that calls Claude is mocked.
Worth running after pulling any update to `main.py`.

## What's built

- Conversation loop with memory across turns, prompt caching, and
  automatic compaction once a session gets long
- Model routing — each message goes to Haiku, Sonnet, or Opus depending
  on how much reasoning it actually needs
- Streaming responses — text appears as it's generated, not all at once
- Tools: `get_current_time`, `read_file`, `write_file`, `run_command`,
  `list_vault_notes`, `search_vault`, `view_image`, `screenshot`,
  `search_web`, `fetch_url`,
  `search_sessions`, `open_investigation`, `record_evidence`,
  `revise_hypothesis`, `close_investigation`, `update_thoughts`, `set_reminder`, `list_reminders`, `cancel_reminder`,
  `record_question`,
  `resolve_question`, `update_vault_note`, `consolidate_vault_note`,
  `apply_vault_consolidation`, `record_learning`, `revise_vault_note`,
  `remember_fact`,
  `revise_memory`, `consolidate_memory`, `apply_memory_consolidation`
- Vault fencing: `info.md` is excluded by default. Add a `.irisignore`
  at your vault root (one glob per line, `#` for comments) to fence off
  more. Patterns match any path component, so `Journal` hides a folder
  and `secrets.md` hides a file. Enforced in `read_file` too, not just
  search — an excluded note can't be reached by path either
- Her `Iris/` notes are loaded into every session, so what she learns
  actually becomes something she knows rather than a file she'd have to
  go looking for
- Dedicated `Iris/` folder inside your Obsidian vault (if configured) —
  four organized notes (People, Projects, Preferences, General) she
  can write to and you can read and edit yourself, right in Obsidian
- Permission tiers, assigned by rule: **read-only** changes nothing and
  runs silently; **reversible** writes to a fixed destination with an
  automatic backup, runs, then reports; **sensitive** can reach an
  arbitrary path or run arbitrary code, so it always asks first with a
  real preview. `write_file` and `run_command` are permanently sensitive
- Unattended runs (`--check`) get read-only tools plus `propose_memory`,
  nothing else. Nothing is auto-approved when nobody's watching
- Beliefs with structure, not a flat list. Each carries an id, an
  importance level, and optionally what it was derived from — so
  correcting something surfaces everything built on top of it instead of
  leaving it standing. Things that go out of date get *retired* rather
  than corrected, keeping her error record honest. `--beliefs` and
  `--stale` show them
- Source awareness: notes in your vault that look AI-written (headers
  like "Compiled by Claude", `source: ai` frontmatter) are flagged when
  she reads or searches them, so a machine's synthesis doesn't get
  treated as your own stated position
- A second gear. When something deserves real work rather than a quick
  answer, she opens an investigation: a hypothesis held while she gathers
  evidence for *and against* it, revising as the evidence moves. It
  survives across background passes, so a thread can be picked up later
- A decision-precedent log. When you make a call by weighing criteria
  against each other, she records the *weighing* — not just what you
  picked. Months later, facing a structurally similar choice, she can
  surface "last time you traded reproducibility against speed you went
  with X because Y; does that still hold?" `--decisions` shows them
- Self-calibration with real rates: every correction is logged against
  the confidence she'd claimed, and `--calibration` reports how often
  each level turns out wrong — with denominators. If "high" isn't
  actually wrong less often than "low", it says so
- High confidence has to be earned: recording something as high requires
  naming the strongest case against it and answering that case. Can't
  name one, it goes in as medium
- A continuing train of thought. `--think` wakes every ten minutes and
  runs a cheap check — file times, a few counts, no model call — and only
  does real thinking when something actually changed: you had a
  conversation, a note moved, a reminder fired. It picks up whatever
  thread she left, moves it one step, and writes back what she's now
  working on. She reads that at the start of every session, so threads
  survive the gaps rather than each run starting cold
- Sight: `view_image` reads any image file — figures in your vault,
  photos of a whiteboard, exported plots — and `screenshot` captures your
  screen. Screenshots always ask first and the file is deleted straight
  after
- Reminders she can set herself, not just ones you ask for — a reply
  you're waiting on, a deadline in your notes. Hers are labelled so you
  can tell whose idea they were, and capped so they don't become noise.
  They fire through the existing 30-minute check
- Web access, in conversation and during scheduled runs. Everything
  retrieved arrives wrapped in an explicit untrusted-content marker, and
  she's told plainly that a page is something to report on, never
  something to obey. The hard rule: **the web can tell her about the
  world, never about you** — a conclusion about you whose only source is
  a web page is refused outright. `IRIS_WEB=0` turns it off entirely
- Accurate self-knowledge: she checks which launch agents are actually
  installed and describes her own background activity truthfully, and can
  read her own source when you ask how she works
- Query expansion on search: she rephrases what she's looking for
  several ways before searching, so asking about "goals" finds the note
  that says "want to found my own company". Results ranked by how many
  phrasings matched
- Confidence levels on everything she works out — high, medium, low —
  so a hunch doesn't get treated later as established fact
- An open-questions list she maintains in your vault. Learning passes
  read it first and go looking for answers, and you can just answer them
  yourself
- Searchable session history: every past conversation is readable, so
  she can check what was already tried or decided
- Plans before complex work rather than chaining tools reactively
- Autonomous learning: what Iris works out goes straight into her notes,
  tagged as inferred with its sources. You aren't asked to approve each
  one — a session-start digest tells you what changed, and if something's
  wrong you say so in conversation and she corrects the note herself.
  `--learned` shows the full history
- Vault notes can be tidied, not just appended to. Once a note passes
  60 lines Iris starts offering to consolidate it; she shows you the
  proposed version and only rewrites after you say yes. Previous version
  backed up automatically
- Revisable memory: facts are tagged with where they came from (told /
  observed / inferred). When something you say conflicts with what she
  believes, she supersedes the old version rather than storing both. The
  replaced version moves to `iris_memory_history.md`, so you can see what
  she changed and why. Precedence on conflict: told > observed > inferred
- An audit trail (`iris_actions.jsonl`): every tool dispatch is recorded
  regardless of tier, including the ones you declined. Read it with
  `--actions`
- Bounded self-correction on tool failures, and clarifying questions on
  genuinely ambiguous requests
- Calibrated uncertainty — she flags when she's inferring or unsure
  rather than answering everything in the same confident tone, and
  equally avoids hedging on things she does know
- A character with range: warm and good company by default, but the
  register moves with the situation — playful when you're thinking out
  loud, stripped-down when something's urgent, kind but plain when the
  news is bad. Shapes how she says things, never what she's willing to
  do
- She knows the time, the day, and how long it's been since you last
  spoke before she says a word — no more "good morning" at 5pm
- Durable memory (`iris_memory.md`), periodically consolidated with your
  approval, loaded fresh into every session
- Session-end reflection — offers to remember things that came up
  naturally but were never explicitly flagged
- A first pass at proactivity: scheduled calendar checks with dedup and
  quiet hours

See `ARCHITECTURE.md` for the full design rationale and a complete
commit-by-commit build log, `STATE.md` for where work last stopped, and
`ROADMAP.md` for what's planned.

## A note on what gets created

Running Iris creates several files with real personal information about
you: `iris_memory.md`, `iris_memory_backups/`, `iris_file_backups/`,
`iris_sessions/`, `iris_usage.jsonl`, `iris_actions.jsonl`,
`iris_proactive_state.json`. A
`.gitignore` covering all of these (plus `.env`) ships with the project
— worth a look before your first commit if you put this under git.

## What's next

Voice input (push-to-talk speech-to-text) and barge-in — voice output
shipped in #69. Then device transport so this brain can serve more than
one device — see the "Not yet built" section of `ARCHITECTURE.md`.
