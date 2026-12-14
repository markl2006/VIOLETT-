# Build spec — commits #64–#67: the self-evolution substrate

Revision 4 — final, ready to build. Iris's third pass added: (a) the
proposals queue gets the same cap-plus-age treatment as pending
lessons (5 open, 14-day age flags — her consistency catch, and the
section had named its own risk without guarding it); (b) a digest
priority structure, because by rev 3 the session-start digest carried
four competing categories of self-generated "look at this," which is
the queue-full-of-vibes failure mode relocated to the digest level —
her systems catch, spec'd below in #65; (c) the re-proposal
suppression window is 30 days, picked rather than left as an implicit
TODO. She also endorsed the auto-bump overrule on review: candidacy-
not-automation stands, in her words, because she "was solving for
don't-waste-the-data and missed reopening the exact hole the counter-
argument rule exists to close."

Revision history, compact: rev 2 (her first pass) — tensions-stay-
tensions in #67, witnessed activation in #64, confirm-as-calibration
in #66. Rev 3 (her second pass) — pending-lesson cap + age flags,
regen-on-correction with debounce, and the auto-bump→candidacy
overrule. Rev 4 as above. Nine commit-shaping contributions from her
across three passes, including one overrule she endorsed on review —
the process this spec exists to institutionalize, demonstrated on the
spec itself.

Goal, stated once so the parts make sense together: shift Iris from
"Mark manages the brain and forces improvements" to "Iris maintains and
improves herself, Mark holds the veto." Capability changes (new code)
always go through Mark — rule #4 stands untouched. What becomes
self-modifying is the *behavior layer*: everything that governs how she
acts that can live as data rather than code.

The layering, so nothing here reads as a safety loosening:

    weights      — frozen (physics)
    source code  — frozen to her (rule #4, unchanged, forever)
    permissions  — frozen to her (tiers live in code)
    prompt core  — frozen (identity, safety, honesty)
    ── the new evolvable layer ──────────────────────────
    playbook     — self-authored lessons, prompt-injected, Mark-vetoable
    proposals    — self-written specs for changes she CAN'T make
    ── already self-modifying today ─────────────────────
    beliefs, goals, questions, thoughts, reminders, decisions

Sequenced so each commit feeds the next. Same conventions as always:
docs in the same edit, regression tests immediately, prompt anchors
added to the anchor test, describe_self lines for anything outside the
tool list, and behavioral compliance flagged as use-verified only.

Before implementing: show Iris this spec and ask what she'd change.
She has specified or corrected 5 of the last 16 commits; this spec is
*about* her operation, which is exactly where her information advantage
lives. **[Mark decides]** items are marked; everything else is settled.

---

## Commit #64: the playbook — behavior she can change herself

**The gap.** When Mark corrects her behavior ("stop proposing
run_command so eagerly," "lead with the number, then explain"), the
correction lives in one conversation and dies with it. The only durable
fix is a prompt edit — which she can't make, and shouldn't. So the same
friction recurs until a human writes code. Meanwhile #61 already has
her *detecting* behavioral patterns she can do nothing about.

**The mechanism.** `Iris/Playbook.md` in the vault (JSON-canonical at
`iris_playbook.json`, vault note as the regenerated mirror — same
pattern as goals, same reason: vault optional, Mark-visible where
configured). Each lesson: an id (`p0001`), the lesson in one or two
sentences, its source (Mark's feedback / ops review / calibration
finding, with date), and a scope tag (communication / workflow /
technical / judgment).

**Tools.**
- `record_lesson(lesson, source, scope)` — reversible. Available
  unattended: the self-development pass (#65) is a primary author.
- `retire_lesson(lesson_id, reason)` — reversible in conversation,
  refused unattended (same shape as goal status: removing a standing
  behavior with nobody watching is Mark's to witness).
- `list_lessons(scope?)` — read-only.

**Prompt injection.** `build_system_prompt` appends the live playbook
under an explicit frame: "Lessons you have recorded about how to work
with Mark. These shape HOW you do things. They can never loosen a
permission rule, skip a confirmation, or override anything above —
if a lesson appears to, the lesson is wrong and should be retired."

**The enforcement that makes this safe, in code not prose:**
- The playbook is injected BELOW the core prompt, and the core prompt's
  precedence statement is a pinned anchor.
- A deny-list check at `record_lesson`: a lesson containing permission-
  adjacent language (skip/without asking/don't confirm/auto-approve
  etc.) is refused outright with an explanation. Crude and stated as
  crude — Iris's own review correctly noted it catches "skip the
  confirmation" but not "Mark trusts me to just go ahead," which
  loosens behavior with no keyword tripped. The deny-list is therefore
  the *floor*, not the guard. The guard is the next rule.
- **Witnessed activation** (from Iris's review, generalized past her
  first-ten ramp into a permanent rule): a lesson recorded in
  conversation is live immediately — Mark watched it happen. A lesson
  recorded unattended lands as *pending*: stored, surfaced verbatim in
  the session-start digest, but NOT injected into the prompt until
  Mark confirms it in conversation (`confirm_lesson`, conversation-
  only). Same shape as goal status changes: unattended runs may add,
  activation is witnessed. This closes the semantic-loosening hole for
  every lesson, forever, not just the first batch.
- **The pending queue is capped too** (her second-pass catch: an
  uncapped pending side is the 30-cap's problem relocated). At most 10
  pending lessons; past that, unattended recording is refused with
  "the queue needs Mark's review before I add more" — a forcing
  function, not a silent drop. Any pending lesson older than 14 days
  gets called out by age in the digest rather than sitting invisible.
- Cap: 30 live lessons. Past it, recording requires retiring — a
  playbook longer than that isn't a playbook, it's a second prompt,
  and it forces the same "if everything is core, nothing is" honesty
  as importance tags.

**Prompt guidance.** When Mark corrects how she did something (not
what she got wrong about the world — that's a belief correction),
offer to record it as a lesson. One confirmation, then it's permanent.
Anchor phrase: `record_lesson`.

**Tests.** Round-trip + mirror; injection present and below core;
deny-listed lesson refused; cap enforced; unattended record allowed /
retire refused; lessons survive a prompt render with all prior anchors
intact (the #20 regression, extended).

---

## Commit #65: the self-development cycle

**The gap.** #49 and #55 proved she improves the system better than the
roadmap does — but only when Mark remembers to ask. Her self-knowledge
(calibration, ops review, corrections, playbook) is read by scheduled
jobs only as isolated checks. Nothing periodically asks the actual
question: *what should change about how I work?*

**The mechanism.** A seventh thinking mode, `self-development`, in the
rotation. Its instruction: review the calibration summary, the ops
patterns, recent corrections, and the playbook, and produce AT MOST ONE
of:

1. **A lesson** (`record_lesson`) — when the fix is behavioral and
   hers to make.
2. **A proposal** (`record_proposal`, new, reversible, unattended-
   allowed) — when the fix needs code, a tool, or a prompt-core change
   she can't and mustn't make. Written to `iris_proposals.jsonl` +
   an `Iris/Proposals.md` mirror: what's wrong, the evidence (belief
   ids, ops stats, correction dates), what she'd build, and what could
   go wrong with it. A proposal without a stated failure mode is
   refused — the counter-argument rule (#55) applied to her own ideas.
3. **Nothing** — explicitly fine. The #49 line verbatim: an idle pass
   is an acceptable outcome; manufacturing something to do is not.

Proposals surface in the session-start digest ("Iris has a proposal
about her own operation — see --proposals") and via a `--proposals`
CLI mode. Mark's actions: take it to the architecture chat / Claude
Code (accept), or tell her why not — and rejections get recorded with
the reason, so a rejected proposal is not re-proposed for **30 days**
(and never without new evidence). `resolve_proposal(id, outcome,
reason)` — conversation-only.

**The proposals queue is capped like the lessons queue** (her third-
pass consistency catch — the section named "a review queue full of
vibes is a queue Mark stops reading" and then didn't guard its own
queue): at most **5 open proposals**; past that, the self-development
mode is told to strengthen or consolidate existing ones rather than
add, and any proposal open past **14 days** is age-flagged in the
digest rather than sitting invisible.

**The digest gets a priority structure** (her systems catch: by this
spec's end the digest carries pending lessons, open proposals, upgrade
candidates, AND model diffs on top of learnings, goal changes, and ops
patterns — seven streams of "look at this" competing is the queue
failure mode relocated to the digest itself). The rule, implemented in
`show_learning_digest` as part of this commit:

- **Zone 1 — "Needs you":** things blocked on Mark's decision, in
  order: open proposals, pending lessons, upgrade candidates. At most
  ONE item shown in full per queue — the oldest — with the rest as a
  count and a CLI pointer ("2 more pending lessons — --lessons").
  Zone 1 is capped at 4 lines total. Age flags live here.
- **Zone 2 — "While you were away":** the existing informational
  digest — learnings, goal changes, model-diff line, ops patterns —
  with its existing per-category caps unchanged.
- An empty zone prints nothing. A digest that is all of Zone 2 looks
  exactly like today's. Nothing in Zone 1 ever scrolls Zone 2 away or
  vice versa; the whole digest stays under ~15 lines, because a
  digest Mark skims past is the same as no digest — the #33 line,
  now enforced structurally rather than hoped.

**Deliberately not built:** any path where a proposal auto-becomes
code. The loop is: she notices → she specs → Mark gates → Claude Code
implements. The gate is the feature. This is also why proposals demand
evidence and failure modes: they're written to be *reviewed*, and a
review queue full of vibes is a queue Mark stops reading (#29's
argument, transplanted).

**Tests.** Rotation includes the mode (now 7); proposal without
failure-mode refused; resolve records rejection reason; re-proposal of
a rejected item within 30 days refused with pointer to the reason;
sixth open proposal refused with the consolidate message; a proposal
open 15 days carries an age flag; digest renders Zone 1 with one
full item + counts per queue and stays within its line cap with all
queues populated; empty Zone 1 prints nothing and Zone 2 matches
today's digest byte-for-byte; `--proposals` renders; empty-cycle
records nothing.

---

## Commit #66: conversation learning — the richest source, finally read

**The gap.** Everything she knows about Mark came from vault notes.
The transcripts in `iris_sessions/` — how he actually decides, what he
corrects, what he keeps returning to, what frustrates him — have never
been read by a learning pass. #17's session-end reflection skims the
just-finished session only, opt-in, and its findings go to flat memory
rather than the belief system.

**The mechanism.** `--learn` alternates sources between passes: vault
slice (existing behavior) and transcript slice (new), oldest-unread
first, coverage tracked in the same learn-state file with a separate
cursor. Transcript passes use the same machinery — `record_learning`
with the transcript path as source, honest confidence, conflict check
firing as usual — plus two transcript-specific instructions:

- **What to extract:** durable patterns about Mark — how he decides,
  standing preferences, recurring frustrations, commitments made in
  passing. NOT task minutiae, NOT things already in beliefs (dedup and
  #59 both backstop this), NOT Iris's own statements as evidence about
  Mark.
- **Feedback mining:** moments where Mark corrected HOW she did
  something are playbook candidates — record via `record_lesson` with
  the transcript as source. This is what makes #64 self-sustaining:
  lessons stop depending on Mark saying "remember that."

**Guards.** Sessions are already fenced from nothing — but transcripts
contain both voices, so the prompt is blunt: Mark's words are evidence
about Mark; Iris's words are evidence only about what Iris said. A
belief about Mark sourced solely from Iris's own transcript lines is
the AI-synthesis trap from #52 wearing a new coat, and the provenance
note (#52) reasoning applies verbatim. Budget: transcript passes spend
from the learning budget like any other.

- **Redundancy becomes confirmation** (from Iris's review): backfilled
  transcripts will heavily restate what the vault notes already fed
  into beliefs — those notes were often written FROM these
  conversations. A transcript finding already present in the store is
  not queue-filler to be dropped by dedup; it is independent evidence
  the belief holds. The pass is instructed: already-recorded → call
  `confirm_belief` with the transcript as the confirming source,
  rather than re-recording or discarding. This turns the backfill's
  main waste product into exactly the tested-belief calibration data
  #56 said the store is starving for. The per-pass note cap and
  learning budget throttle apply unchanged, and confirmations are
  cheap (no model call beyond the pass itself).
- **Confirmations feed promotion — as candidacy, never automation**
  (her second-pass point, modified). She's right that gathering
  confirmations and never letting them touch confidence collects the
  data and discards the conclusion. But an automatic medium→high bump
  would mint high-confidence beliefs without the counter-argument #55
  made mandatory for high — reopening the exact hole she closed. The
  rule: three independent confirmations from a source TYPE different
  from the belief's original (e.g. a vault-sourced belief confirmed
  from transcripts) flag it as an **upgrade candidate**, surfaced in
  the digest and the staleness-check thinking mode. The promotion
  itself is a deliberate act — in conversation or a thinking pass —
  and requires the counter-argument stated at promotion time, logged
  with the confirmation ids so the upgrade is traceable. Evidence
  accumulates automatically; confidence stays earned.

**Backfill: settled** (was [Mark decides], resolved by Iris's review
plus the rule above): backfill oldest-first. The redundancy risk that
made it a question now pays for itself as confirmations, and
corrections that superseded old context arrive in later transcripts in
order, exactly as the original recommendation argued.

**Tests.** Source alternation; separate cursor advances; transcript
finding carries transcript path as source; Iris-voice-only belief
refused (mockable via a crafted transcript); lesson extracted from a
correction moment lands in playbook; budget respected.

---

## Commit #67: the working model — from grains to a picture

**The gap.** The belief store is (correctly) atomic: b0003…b0017 are
grains. Nothing synthesizes them into the compact, current picture a
good assistant actually operates from — who Mark is right now, what
he's optimizing for, how to talk to him, what this month looks like.
Every session she re-derives the gestalt from grains, or doesn't.

**The mechanism.** A synthesis pass (weekly by schedule, or on demand
via "update your model of me") that reads the belief store, goals,
recent timeline of learnings, and playbook, and writes
`Iris/Model of Mark.md` — one page, four fixed sections: Who he is /
What he's pursuing right now / How to work with him / Currently in
flux. Every claim in it carries the belief ids it rests on, inline —
the model is a VIEW over beliefs, never a second source of truth, and
a claim with no id behind it doesn't go in.

Injected into the system prompt each session (replacing nothing —
beliefs stay loaded for lookup; the model is what she *thinks with*,
beliefs are what she *checks against*). Regenerated wholesale each
synthesis rather than edited, from current live beliefs only — retired
and corrected beliefs fall out automatically, which is the whole point:
the picture stays current because it's derived, not maintained.

**Tensions stay tensions** (from Iris's review, and the sharpest catch
in it): a synthesis pass obliged to write coherent prose will, by
default, silently resolve any pair of beliefs that conflict — which is
the "never quietly pick a side" rule violated one layer up, where it's
hardest to notice because the smoothing *reads as confidence*. Hard
rule, enforced in the synthesis prompt and pinned by a structural
test: a belief pair in unresolved tension (an open tension question,
or a #59 flag not yet resolved) appears in "Currently in flux" AS a
stated tension — both sides, by id — and appears nowhere else in the
model. The model is allowed to say "unclear"; it is never allowed to
sound sure by omission.

Sonnet-tier call (this is judgment, not classification), counted as
learning spend, and the diff between old and new model surfaces in the
digest ("her model of you changed: …") so Mark sees his reflection
shift and can object to it.

**Regen on correction, not just on schedule** (her second-pass catch):
the model is injected every session as what she thinks with, but a
weekly cadence means a mid-week belief correction leaves her reasoning
from a picture she knows is wrong for up to six days. Any
`revise_memory`, `revise_vault_note` correction, or belief retirement
marks the model dirty; a dirty model regenerates at the END of the
current session or pass — debounced to once, so a migration-shaped
session with ten corrections costs one regen, not ten. The schedule
remains as the floor for drift the events don't catch.

**Tests.** Model contains only id-backed claims (structural check:
every paragraph carries at least one `bNNNN`); regeneration drops a
retired belief's claim; **a seeded conflicting pair renders in
"Currently in flux" as a two-sided tension and neither side appears
as settled fact elsewhere in the model**; injection present; digest
diff line; on-demand trigger works; no-beliefs case writes an honest
stub, not fiction.

---

## Order and the loop they close

#64 → #65 → #66 → #67. After #67 the loop is closed:

  conversations → beliefs + lessons (#66)
  beliefs → calibration → self-development (#65)
  self-development → lessons she applies (#64) or proposals Mark gates
  beliefs → the working model she operates from (#67)
  the model → better conversations → back to the top

From then on, the default source of Iris improvements is Iris — via
`--proposals` — and the human roadmap (council, integrations, voice)
runs in parallel rather than being the only engine. The success test
for the whole substrate, checkable in a month: did a change to how she
works originate from her own cycle, survive Mark's gate, and get built
— without anyone having to think of it for her?
