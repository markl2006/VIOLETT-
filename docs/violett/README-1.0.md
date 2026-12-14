# VIOLETT

**Voices in our lives echo through time.** VIOLETT is the Windows,
voice-first successor to Iris. On Windows, open **VIOLETT Host Manager**
from the desktop or run [VIOLETT Host Manager.cmd](VIOLETT%20Host%20Manager.cmd).
Choose **Open Prime** to open [127.0.0.1:8765](http://127.0.0.1:8765).
See the [Windows host setup](docs/violett/prime_host_5h/HOST_SETUP_WINDOWS.md)
for installation, startup, and recovery.

## Project layout

| Folder | Contents |
| --- | --- |
| `violett/`, `memory/`, `tools/` | Voice runtime, durable memory code, and tools |
| `docs/violett/`, `docs/iris/` | Current roadmap, architecture, and historical Iris documentation |
| `tests/` | Automated regression suites. Run `python -m pytest` from the project root. |
| `experiments/voice/` | Voice samples, tuning runs, and manual checks that may need hardware or an active service |
| `state/` | Local Iris records, backups, sessions, voice feedback, and caches |
| `archive/iris/` | Branding, Mac launch-agent templates, and the original archive |
| `assets/`, `g2_bridge/`, `models/` | Dashboard assets, glasses bridge, and model files |

The Windows launchers and Python entry points are at the project root.
The [current Violett roadmap](docs/violett/VIOLETT_EXECUTION_ROADMAP.md)
tracks completed work and upcoming improvements. Manual voice checks are
kept out of the default test run because they can reach a live voice server
or use the current machine's audio and memory data.

- **Local Kokoro** uses Whisper and Qwen3 4B on the RTX 5080 and the Heart + Nicole
  Kokoro blend on the CPU, with a base pace of 1.25× and pitch of +2 semitones.
  If the cached Qwen model is unavailable, the bundled Llama model is used.
  Use “Remember that…” to save a fact and “What do you remember about…” to
  retrieve it from the local ledger. Pronunciation requests stay local.
  Say “stop talking” or use **Stop speaking** to cut off a reply silently.
  To flag a pronunciation or pacing issue, say “Note that pronunciation issue”
  or click **Flag last reply**. Add a reason or press Enter with the field empty.
  The flag is saved for Learning and in the local feedback log.
  Local memory and transcript archiving work in this mode.
- **Native audio (original prototype)** uses LFM3-Audio-2B for both incoming
  and outgoing speech with the model's stock voice. It remains available in
  the original hub through `/ws/audio?engine=native` after starting
  `start_violett_native.bat`. The hosted Prime browser conversation uses
  push-to-talk with local Whisper and Kokoro.

In the Prime web app, Claude assistance is off by default. The Windows
owner can enable it for local sessions by setting `VIOLETT_PRIME_ALLOW_CLOUD=1`
in the existing `.env` and explicitly selecting it for a turn. With a
configured Anthropic API key, Violett can route comparison and synthesis to
Haiku or implementation and deeper analysis to Sonnet. Selected prompts
and relevant conversation history go to Claude and use API credits.

Local inference and voice synthesis require no paid API calls. Native audio begins replying after you
finish speaking. The first reply can take longer while the model warms up.

### Sandbox

The [Genesis specification](docs/violett/GENESIS_SPEC.md) is the long-term design reference.
The [architecture assessment](docs/violett/GENESIS_ASSESSMENT.md) compares it with the running
Sandbox. The [Genesis roadmap](docs/violett/GENESIS_ROADMAP.md) defines the first experiment and its acceptance tests.

The Sandbox is a local feature-development lab. **Lab status** shows what Violett is
building or testing. **GPU and compute** shows GPU utilization and the inference
spent on experiments. **Variants** contains each feature, its result, its source
and the paired answers behind the result.

Violett chooses a useful idea, then writes a small program for the conversational
feature interface. Each experiment gets two working copies based on the same
local model, conversation settings and feature interpreter. The base has an
empty feature file. The variant adds the program Violett wrote. Both use the
installed model weights. The feature language can select and organize attributed
passages from a conversation for the answering model. It can also count matching
items and total explicit time estimates.

The lab compares the two copies on the same example conversations. It tests
unseen wording and unrelated requests, and records gains, regressions and ties.
The result is a report. The working copies and their manifests are under
`state/sandbox/feature-experiments/`. Pause and resume are available in the
Sandbox. An active conversation has priority over background inference.

Learning is paused. Flagged replies, including flags with an empty reason, are
saved in the local Learning inbox for later.

### Sources, corrections and drafts

- Say “Search my vault for thermal fixture,” then “Where did you get that?”
  or “What else does that note say?” to name the source or read the next
  short excerpt.
- Say “Search the web for NASA's Artemis II mission” or ask a current
  question such as “What is the latest Python release?” Paste a public
  HTTP(S) link to have Violett read it. Web sources appear in the dashboard,
  and “Where did you get that?” brings them back. Search sends the query to
  public search providers. Set `VIOLETT_WEB=0` to keep these turns offline.
- To reopen a known source, say “Open the note Bench Log.” If more than one
  note has that title, include the vault-relative folder, such as
  “Open the note Lab/Bench Log.”
- After a recall, ask “Where did you get that?” to hear the source and date.
  Say “Correct that memory to…” with the replacement fact, or “Retire that
  memory.” Retired wording is omitted from future voice recall and retained
  in the local revision record.
- Say “Draft a vault note titled Bench Plan with Test the fixture.”
  Review the draft on screen and select **Approve** or **Cancel**. Approved
  notes go into `Violett/Drafts` and decisions go into Iris's action log.
  Say “Undo the last draft” in the same conversation and approve the move
  into the Retired folder. A draft that has been edited stays in place.
- Ask “What did you do?” or choose **Recent actions** to review draft decisions
  from earlier conversations. The dashboard shows the date, path, and outcome.
- Keep talking after a short thinking pause. If a reply starts early and
  your speech resumes soon enough, Violett joins the speech fragments and
  shows **Joined your thought** in the transcript.

### Phone, earbuds and G2

Prime's browser app uses the Windows host and conversation history on
every device. For private Mac or phone access, follow the
[Tailscale Serve and device pairing guide](docs/violett/prime_host_5h/CONNECT_MAC.md).
Pair earbuds through the device's Bluetooth settings and select them for
audio.

The following Even Hub prototype steps use the original experimental hub.
The commissioned Prime web app serves the conversation interface and its own
API. Open `/g2` on the prototype hub for the text HUD preview. For glasses
testing, open the prototype endpoint in Even Hub Prototype Mode, then select
**Connect Even Hub**. The bridge uses Even Hub SDK 0.0.16 from
`%LOCALAPPDATA%\Violett\evenhub\index.js`. With the R1 paired in Even Hub,
tap it to start or stop the glasses mic. The browser also has controls
to advance through the text and to start or stop the mic.
[Even Hub device testing](https://hub.evenrealities.com/docs/cli/project)

For a standalone private Even Hub build, use the same HTTPS origin reported
by Tailscale Serve. The packer bundles the cached SDK and grants access to
that origin and the glasses microphone. It uses Even Hub CLI 0.2.0 from
`%LOCALAPPDATA%\Violett\evenhub\cli-0.2.0\main.js`.

```powershell
python g2_bridge/pack.py --hub https://your-pc.your-tailnet.ts.net --output violett.ehpk
```

The generated file is ready for private testing in your Even Hub account.
[Even Hub packaging](https://hub.evenrealities.com/docs/ship/packaging)

The native launcher expects the Windows x64 Vulkan build of
[llama.cpp b12359](https://github.com/ggml-org/llama.cpp/releases/tag/b12359)
extracted into `%LOCALAPPDATA%\Violett\native-b12359\runtime`. Download the
[LFM3-Audio-2B GGUF model and projector](https://huggingface.co/LiquidAI/LFM3-Audio-2B-GGUF/tree/main)
into `%LOCALAPPDATA%\Violett\native-b12359` as `audio-q4.gguf`
(`LFM3-Audio-2B-Q4_K_M.gguf`) and `mmproj-q4.gguf`
(`mmproj-LFM3-Audio-2B-Q4_K_M.gguf`). The runtime listens on loopback port
8081. If you change it, set `VIOLETT_NATIVE_PORT` for both processes.
The native endpoint waits for 416 ms of silence by default. Set
`VIOLETT_NATIVE_END_SILENCE_MS` on the dashboard server to tune that trade-off.

## Iris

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
cp archive/iris/launch_agents/com.mark.iris.learn.plist ~/Library/LaunchAgents/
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
cp archive/iris/launch_agents/com.mark.iris.check.plist ~/Library/LaunchAgents/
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
python -m pytest tests/test_main.py -v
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

See the [Iris architecture](docs/iris/ARCHITECTURE.md) for the design and
build log, the [Iris handoff](docs/iris/STATE.md) for its last recorded
state, and the [Iris roadmap](docs/iris/ROADMAP.md) for its planned work.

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


## Legacy snapshot setup

The root README and Architecture.md describe the GitHub project. This page documents the
1.0 snapshot. Run commands from the repository root.

- Start with the root requirements files for the core CLI and pytest. Runtime entry
  points also use FastAPI, Uvicorn, python-dotenv, NumPy, PyTorch, websockets,
  sounddevice, google-genai, aiohttp, beautifulsoup4, and psutil. The local voice
  and inference paths also import faster-whisper, onnxruntime, kokoro-onnx,
  llama-cpp-python, silero-vad, and SciPy. Install the wheels appropriate for your
  Python version and hardware. For FastAPI file uploads, install python-multipart.
  Use pytest-asyncio for async regression tests. The browser checks require Node.js
  and Playwright.
- Copy the root .env.example to .env and supply your own local credentials for the
  cloud providers you enable. Set IRIS_VAULT_PATH and VIOLETT_MEMORY_VAULT to your own
  vault as needed. Use a separate empty vault while testing.
- Supply compatible local model weights separately for voice conversion, speech
  recognition, and local inference. The converter's JSON configuration is included.
- See [the PRIME Windows host guide](prime_host_5h/HOST_SETUP_WINDOWS.md) for
  host setup and [the GENESIS spec](GENESIS_SPEC.md) for evaluations and retrieval.
