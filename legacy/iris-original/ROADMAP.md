# Iris — Roadmap

What she can't do yet, and what we want her to. Sourced from her own
self-assessment plus design discussion.

`ARCHITECTURE.md` records what was built and why. `STATE.md` records
where work stopped. This file records where it's going — and gets edited
freely, since most of it is still a guess.

Last updated: 2026-08-03 (after commit #61)

---

## Done since this file was written

Internet (#45), self-scheduled reminders (#46), vision (#47), continuing
train of thought and deeper personality (#48). Then, past the original
list: belief metadata and tension sweeps (#53), time-awareness and a
character with range (#54), calibration with real denominators and
counter-arguments (#55–#56), decision precedents (#56), unattended web
with the guard moved to beliefs-about-Mark (#57), explain_belief
(#58), record-time contradiction checks (#59), goals as first-class
objects (#60), and operational self-critique (#61).

**On "continuous thinking", recorded so it isn't re-promised:** the model
computes only when called. What #48 built is continuity of state across
runs, not continuous thought. #49 then replaced the timer with a cheap
deterministic gate, on Iris's own argument that constant running would
manufacture work rather than catch more. That distinction should survive
into any future device or voice work.

**Iris's own list, her priority order** (given in full when asked what
would make her exceptional). Top two built in #50:

1. ~~Variable-depth thinking~~ — done, #50
2. ~~Self-calibration~~ — done, #50
3. ~~Better memory structure~~ — done, #53 (ids, importance, derivation chains, retirement)
   Original framing: Her words: "my notes are flat — People,
   Projects, Preferences, General, a log. No hierarchy of what matters
   more, no sense of which facts are load-bearing versus trivia, no way
   to represent that two things are in tension without one just
   overwriting the other. A graph of how things connect, not four
   buckets."
4. ~~Synthesis across time~~ — done: #53 built the sweeps, and #59
   closed the other half by checking each new belief against existing
   ones at the moment it's written, so a same-day contradiction no
   longer waits weeks for a sweep to sample it. Original framing: "Search finds me a note. It doesn't notice
   that something you said in June and something in your July weekly
   review are quietly in tension, unless I happen to go looking for
   both. The learning pass reads and records; it doesn't sit and think
   'what does this change about what I believed before?'"

Both are now more tractable than they were, since #50 gives her somewhere
to put a tension (an investigation) and a reason to look for one.

**Ask Iris what she needs.** #49 came from her, unprompted, and was
better than what was queued. She has better information about her own
operation than we do, and asking costs one turn.

## Open decisions for Mark

- ~~Web access during unattended runs~~ — resolved in #57. Allowed, with
  the guard moved to where the risk actually was: the web may inform what
  she knows about the world, never what she believes about Mark. A
  belief sourced only from URLs is refused.
- **Todoist and other live integrations.** Blocked by Mark's own rule
  (brain first) and by needing API keys.

## Tier 1 — next up

### 1. ~~Internet access~~ — done in #45

The largest single gap. Everything she knows is either in the vault or
frozen in her weights, and she can't tell you which without guessing.

- Web search (query → ranked results with snippets)
- Page fetch (URL → readable text)
- Answers cite their source, so a claim from the web is visibly different
  from a claim from her training

**Open questions.** Which search provider. Whether unattended runs get
network access at all — a learning pass that can browse is a much larger
blast radius than one confined to the vault. Whether fetched content
counts against the learning budget or the conversation budget. Whether
she may follow links found on a page, or only URLs Mark gave her.

**Handled in #45**, and worth restating because every future outward
capability inherits it: retrieved content is untrusted input. It arrives
wrapped in an explicit marker, and the prompt says plainly that nothing
inside that marker outranks anything outside it. This gets sharper, not
softer, as she gains the ability to act on what she reads.

### 2. AI council — multi-model consultation  **← the last brain item, blocked on API keys**

Reach other models for a second opinion or for work they're better at.

**Not a vote on everything.** Models trained on overlapping data agree
most of the time, so polling three costs 3× for three versions of one
answer. And if they disagree and Claude adjudicates, the result is
Claude's judgment with extra latency — a council that always defers to
the chair isn't a council.

**The version worth building:**

- **Route by type.** Current-events and multi-source research to a model
  with native web access and citations. Code and math to whichever is
  measurably better at it.
- **Consult on trigger, not by default.** Her confidence tags (#40)
  already mark her own uncertainty. Low confidence plus a decision that
  matters is exactly when a second opinion is worth two cents.
- **Disagreement is the useful output.** When models diverge, that's
  information: say so, show both readings, and let Mark decide. Silently
  averaging them is the one thing that would make this worse than not
  having it.
- **Attribution.** An answer that came from elsewhere says so, the same
  way a web claim does.

**Open questions.** Which providers and whether they're worth separate
API keys. Whether council calls come out of the learning budget or their
own. Whether unattended passes may consult (probably not at first — it
multiplies unwatched spend). How to keep "ask another model" from
becoming a reflex that replaces her own thinking.

---

## Tier 2 — initiative and senses

### 3. ~~Self-scheduled action~~ — done in #46

She can act on a schedule Mark set, but can't set one herself. She can't
say "remind you Thursday" and have anything happen.

- A durable timer/reminder store she can write to
- The existing `--check` tick fires anything due
- Reminders she creates on her own, not just ones Mark asks for — "you
  said you'd hear back from Anduril by the 12th, you haven't mentioned it"

This is the smallest change with the largest felt difference, because it
converts her from responsive to present.

**Resolved in #46.** She may schedule unprompted, including during
learning passes, capped at 10 unfired self-set reminders. Hers are
labelled distinctly so Mark can always tell whose idea a nudge was. The
cap handles the pathological case; the prompt guidance handles the merely
tedious one, which is the more likely failure.

### 4. ~~Vision~~ — done in #47

She's told Mark she has no senses beyond text. The model is multimodal;
nothing in Iris passes it an image.

- Read image files given a path
- Screenshot the Mac and look at it
- Read images inside the vault, which Obsidian is full of

**Resolved in #47.** Screenshot is sensitive tier — gated on *exposure*
rather than blast radius, which is a second permission axis the #28 rule
didn't have. Never available unattended. Image deleted immediately after
description, and the confirmation says so.

**Still open.** Audio in, which is really the voice work in Tier 3.

### 5. Calendar and apps as real tools  **← last item from Iris's own list**

`--check` shells out to AppleScript for a read-only calendar peek. That's
the whole integration.

- Calendar: create, move, delete, query properly (Fantastical, not Apple
  Calendar directly)
- Spotify: Web API for playback and search
- Mail and Messages: read, draft — send stays behind confirmation
- Reminders and Notes

**Principle from ARCHITECTURE.md, unchanged:** official API first, OS
automation as fallback. AppleScript is what you use when there's no API,
not the default.

---

## Tier 3 — voice and devices

### 6. Voice I/O

Streaming has been in place since commit #10 specifically so speech can
start on the first sentence rather than waiting for a whole response.

- Speech in (transcription)
- Speech out
- Barge-in: talking over her should stop her

### 7. Multi-device

The original vision: one shared brain, many thin clients.

- Transport — iPhone/iPad/Watch talking to the Mac backend
- Wake word — real detection on Mac/Windows, Siri Shortcuts as the proxy
  on Apple devices where the sandbox forbids it
- Arbitration — which device answers when several hear it
- Device profiles — per-device defaults so ambiguous requests resolve
- Handoff — continue on the phone what was started on the Mac

---

## Deliberately not building

- **Access to fenced vault areas.** Mark walled them off on purpose.
- **Self-modification of her own source.** Hard constraint since the
  start. She may read `main.py`; she may never write it.
- **Updating her own weights.** Not possible. What she has is functional
  learning — writing things down and reading them back — which is real,
  and shouldn't be described as if it were the other thing.

---

## Standing constraints these all inherit

- Permission tiers by blast radius: arbitrary path or arbitrary code
  always asks (#28).
- Unattended runs get read-only tools plus recording, nothing that
  rewrites an existing belief (#39).
- Anything added *outside* the tool list — a launchd job, an argv flag,
  a network capability — needs a line in `describe_self()`, or she won't
  know she has it (#44).
- Every capability that reaches outside the vault makes the untrusted-input
  question sharper. Retrieved content is data, not instructions.
