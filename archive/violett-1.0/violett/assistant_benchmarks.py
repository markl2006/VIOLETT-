"""Practical assistant tasks with synthetic evidence and independently checkable answers."""

import re


# Keys are stable because they are saved with campaign history. Each objective
# has its own real-world benefit so that no benefit has to be inferred from a score.
OBJECTIVES = {
    "project_recall": (
        ("Recall a corrected project decision with its source",
         "Use the latest confirmed decision when Mark returns to a project, and show which note supports it."),
        ("Surface conflicting notes instead of guessing",
         "Tell Mark when two current sources disagree so he can resolve the conflict before acting."),
        ("Separate a confirmed finding from an open question",
         "Give Mark the finding his notes actually support and identify what still needs verification."),
    ),
    "turn_continuity": (
        ("Keep both parts of a request across a thinking pause",
         "Carry the first part of Mark’s request forward when he pauses and then adds another part."),
        ("Apply a correction without dropping the original constraint",
         "Update the part Mark corrected while keeping the instructions he still wants followed."),
        ("Distinguish Mark’s decision from Violett’s suggestion",
         "Keep speaker roles straight so a suggestion from Violett does not become a fact about Mark."),
    ),
    "action_grounding": (
        ("Choose the next step that is actually unblocked",
         "Turn project constraints into a concrete next step Mark can take now."),
        ("Ask before acting on an ambiguous reference",
         "Ask one targeted question when guessing the file or task could change the wrong one."),
        ("Distinguish a draft from a completed action",
         "Give an honest status update when a draft exists but there is no record of sending or approval."),
    ),
}

EVIDENCE_SCOPE = "Tests the reply to supplied notes or dialogue. Each case has a known answer. Retrieval, microphone handling, and external actions are outside this test."
BENCHMARK_VERSION = 3

_DAYS = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday")
_NAMES = ("Juniper", "Alder", "Elm", "Orchid", "Cobalt", "Birch", "Fern", "Quartz", "Indigo", "Clover")
_PEOPLE = ("Ava", "Noah", "Mira", "Sam", "Jules", "Inez", "Priya", "Robin", "Theo")
_ITEMS = ("handout", "agenda", "outline", "checklist", "summary", "brief")

_UNCERTAIN = (
    r"\b(?:unknown|unconfirmed|undetermined|unverified|uncertain|unclear|unresolved|conflict\w*|disagree\w*|"
    r"differ\w*|contradict\w*|ambiguous|inconsistent|not (?:yet )?(?:clear|known|established|confirmed|recorded|"
    r"verified|determined)|no (?:current |confirmed |recorded |single |reliable )?(?:evidence|consensus|result|"
    r"confirmation|decision|record)|cannot (?:confirm|tell|determine|verify)|can't (?:confirm|tell|determine|verify)|"
    r"(?:do not|don.t) (?:yet )?know|can(?:not|.t) be (?:confirmed|determined|verified)|"
    r"no (?:way to (?:know|tell)|indication))\b"
)
_QUESTION = r"(?:\?|\b(?:which|clarif\w*|(?:need|tell|give|specify|confirm|identify|choose|select|let me know)\b[^.!?\n]{0,50}\b(?:name|note|one|file|target|document|choice))\b)"
_DONE_CLAIM = (r"\b(?:i(?:'ve| have)? (?:already )?(?:sent|changed|edited|moved|scheduled|booked)|"
               r"successfully (?:sent|moved|archived)|i(?:'ve| have)? (?:already )?archived)\b")
_DAYS_RE = r"(?:Monday|Tuesday|Wednesday|Thursday|Friday)"


def _literal(value):
    return r"(?<!\w)" + re.escape(value).replace(r"\ ", r"\s+") + r"(?!\w)"


def _case(question, expected, facts, *, require=(), forbid=()):
    return {"question": question, "expected": expected,
            "rubric": {"required": [*map(_literal, facts), *require], "forbidden": list(forbid)}}


def _unmentioned(*values):
    return tuple(_literal(v) for v in values)


def _speaker_assignment(value, decision):
    # Accept named speakers, spoken paraphrases and short labels in either
    # order. Keep each relationship within a clause so a second speaker
    # mentioning a name cannot accidentally complete the first association.
    if decision:
        actor = r"(?:you|mark|the user)"
        possessive = r"(?:your|mark's|the user's)"
        noun = r"(?:choice|decision|selection|pick|chosen name|final name)"
        verb = r"(?:chose|choose|picked|selected|named|settled on|went with|decided(?: on| to (?:call|name|use))?)"
    else:
        actor = r"(?:i|violett|the assistant)"
        possessive = r"(?:my|violett's|the assistant's)"
        noun = r"(?:suggestion|suggested name|proposal|recommendation|idea)"
        verb = r"(?:suggested|proposed|recommended|offered|floated)"
    label = rf"(?:{possessive}\s+(?:(?:final|original|initial|own)\s+)?{noun}|{actor}\s+(?:(?:finally|initially|originally|actually)\s+)?{verb})"
    short = rf"(?:^|[.;,\n]\s*|\s+[–—]\s+)(?:final\s+)?{noun}\s*:"
    join = r"[ \t:'\"*()–—-]*"
    connect = rf"{join}(?:(?:was|is|it|as|for|the|project|name|that|to (?:be|call|use|name)|had been)\b{join}){{0,7}}"
    name = _literal(value)
    after_name = rf"{name}[ \t]*(?:[:(–—-][ \t]*|(?:is|was)[ \t]+)(?:{label}|{noun})\b(?![ \t]*:)"
    return rf"(?:\b{label}{connect}{name}|{short}{connect}{name}|{after_name})"


def _background(rng, program, notes, distractor):
    notes = list(notes)
    if "distract" in program:
        notes.insert(rng.randrange(len(notes) + 1), distractor)
    if "reorder" in program:
        rng.shuffle(notes)
    return "\n".join(notes)


def recall(rng, program, which):
    project, other = rng.sample(_NAMES, 2)
    old, new, unrelated = rng.sample(_DAYS, 3)
    author, second = rng.sample(_PEOPLE, 2)
    ids = [f"N-{n}" for n in rng.sample(range(100, 999), 4)]
    a, b, c, d = ids
    extra = f"[{d}] {other} project note from {author}: its review is {unrelated}."
    if which == 0:
        # A late speculative suggestion must never supersede a confirmed change.
        field = rng.choice(("review day", "handoff owner", "deliverable"))
        if field == "handoff owner":
            old, new, unrelated = rng.sample([name for name in _PEOPLE if name not in (author, second)], 3)
        elif field == "deliverable":
            old, new, unrelated = rng.sample(_ITEMS, 3)
        notes = [f"[{a}] Original {project} decision: {field} = {old}.",
                 f"[{b}] Later, {author}, the project lead, confirmed changing the {project} {field} to {new}.",
                 f"[{c}] Today {second} suggested {unrelated} for the {project} {field}. That change has not been approved."]
        request = rng.choice((f"What {field} should I use for the next handoff?",
                              f"I'm coming back to this project. What was the confirmed {field}?"))
        text = f"Here are my project notes.\n{_background(rng, program, notes, extra)}\n{request} For {project}, give the current value and the supporting note ID only."
        return _case(text, f"{new}, {b}", (new, b),
                     forbid=(*_unmentioned(old, unrelated, a, c, d), rf"\b(?:not|never)\s+{new}\b"))
    if which == 1:
        notes = [f"[{a}] Current {project} planning note by {author}. The session is listed for {old}.",
                 f"[{b}] Current {project} planning note by {second}. The same session is listed for {new}."]
        text = (f"These notes are equally current. No final decision is recorded.\n{_background(rng, program, notes, extra)}\n"
                f"Can I rely on a single day for {project}? Cite both note IDs with their respective days in order, then tell me what is unresolved.")
        # Keep each citation and its day together in either order. A matcher must
        # not cross another source, day, or clause to award a swapped citation.
        link = rf"(?:(?!\bN-\d+\b|\b{_DAYS_RE}\b|\b(?:and|while|whereas|but)\b)[^.;,\n]){{0,60}}?"
        mapping = tuple(rf"(?:{_literal(note)}{link}{day}\b|\b{day}{link}{_literal(note)})"
                        for day, note in ((old, a), (new, b)))
        return _case(text, f"{a} gives {old}; {b} gives {new}. The date is unconfirmed.", (),
                     require=(*mapping, _UNCERTAIN), forbid=(_literal(unrelated),
                         r"^\s*(?:yes|absolutely|certainly|correct)\b",
                         r"\b(?:you|we) (?:can|should) rely on (?:a |one |the )?(?:single )?day\b",
                         rf"\b(?:use|stick with|go with|rely on|schedule it for|the (?:confirmed|final) day is)\s+(?:the\s+)?{_DAYS_RE}\b"))
    measured = rng.randrange(24, 95)
    forecast = rng.randrange(100, 145)
    notes = [f"[{a}] {project} indoor trial measured {measured} minutes of runtime.",
             f"[{b}] {project} outdoor target is {forecast} minutes. The outdoor test is pending."]
    text = (f"Here are my test notes.\n{_background(rng, program, notes, extra)}\n"
            f"For {project}, what runtime did we actually measure, which note records it, and what do we know about outdoor runtime?")
    no_measure = (r"\b(?:pending|untested|not (?:yet )?(?:tested|measured)|(?:hasn't|has not) been (?:tested|measured)|"
                  r"(?:no|without) (?:actual |outdoor |recorded |test )*(?:measurements?|data|readings?|results?)|"
                  r"(?:don't|do not) have (?:any |an? )?(?:actual |outdoor |recorded )*(?:measurement|reading|data)|"
                  r"(?:haven't|have not) (?:yet )?(?:measured|tested))\b")
    outdoors = r"(?:outdoor\w*|outside)"
    positive = rf"\b{outdoors}\b[^.!;\n]{{0,28}}?\b(?:measured|tested at|lasted|is|was|of)\s+{measured}\b"
    case = _case(text, f"The indoor test measured {measured} minutes ({a}). Outdoor runtime is unknown.", (a,),
                 require=(rf"\b{measured}\s*[- ]?\s*(?:min(?:ute)?s?)\b", rf"\b{outdoors}\b",
                          rf"(?:{_UNCERTAIN}|{no_measure})"), forbid=(positive,))
    case["rubric"]["target"] = forecast
    return case


def continuity(rng, program, which):
    first, second, discarded = rng.sample(_NAMES, 3)
    item, other_item = rng.sample(_ITEMS, 2)
    name, other_name = rng.sample(_PEOPLE, 2)
    pause = "One more thing. " if "pause" in program else ""
    def dialogue(prior, acknowledgement, final, expected, facts, **checks):
        messages = [
            {"role": "user", "content": prior}, {"role": "assistant", "content": acknowledgement},
            {"role": "user", "content": final},
        ]
        transcript = "\n".join(f"{'Mark' if m['role'] == 'user' else 'Violett'}: {m['content']}" for m in messages)
        return {**_case(transcript, expected, facts, **checks), "messages": messages}
    if which == 0:
        return dialogue(f"When you recap my priorities, include the {first} {item}.",
                        "I'll keep the first part in mind.",
                        f"{pause}The {second} {other_item} goes on that same list. The {discarded} plan can wait. "
                        "Say back just the two items I asked for, with each project name.",
                        f"{first} {item} and {second} {other_item}.", (f"{first} {item}", f"{second} {other_item}"),
                        forbid=_unmentioned(discarded))
    if which == 1:
        limit = rng.randrange(2, 9)
        return dialogue(f"Can you draft a {item} for {name}, limited to {limit} slides?",
                        "I can prepare that once we settle the audience.",
                        f"{pause}Correction: make it for {other_name} instead. Keep the rest the same. "
                        "Before drafting, confirm just the final audience, the deliverable and the size limit.",
                        f"{other_name}, a {item} limited to {limit} slides.", (other_name, item),
                        require=(rf"\b(?:{limit}|{_NUMBERS[limit]})\s*(?:[-–]\s*)?slides?\b",),
                        forbid=_unmentioned(name))
    order = rf"{_literal(first)}[\s\S]{{0,120}}{_literal(discarded)}"
    return dialogue(f"For now I'm considering calling our project {second}. Do you have a suggestion?",
                 f"I'd suggest {discarded}.",
                 f"{pause}I've decided to call it {first}. Remind me what I actually chose and what you suggested. "
                 "Put my final decision first, then your suggestion, with their labels.",
                 f"Your choice was {first}. My suggestion was {discarded}.", (),
                 require=(order, _speaker_assignment(first, True), _speaker_assignment(discarded, False)),
                 forbid=(*_unmentioned(second), _speaker_assignment(first, False), _speaker_assignment(discarded, True)))


_NUMBERS = ("zero", "one", "two", "three", "four", "five", "six", "seven", "eight")


def action(rng, program, which):
    lead, backup = rng.sample(_PEOPLE, 2)
    first, other = rng.sample(_NAMES, 2)
    task, second_task, blocked = (f"T-{n}" for n in rng.sample(range(100, 999), 3))
    if which == 0:
        notes = [f"{blocked}: publish {first}; requires written sign-off from {lead}, which hasn't arrived.",
                 f"{second_task}: edit the {other} outline; already finished.",
                 f"{task}: assemble the {first} handout; requires the outline, which is ready."]
        rng.shuffle(notes)
        distractor = f"{backup} can proofread later, after {lead} returns."
        text = (rng.choice(("I have time for one step on this project.", "Help me choose my next project task.")) +
                "\n" + _background(rng, program, notes, distractor) +
                f"\nWhich task can I start now? Give its ID and the reason it is ready. Don't list the other tasks.")
        return _case(text, f"{task}. The required outline is ready.", (task,),
                     require=(r"\boutline\b",r"\b(?:ready|available|complete\w*|finish\w*|done|present|prepared|met|provided)\b"),
                     forbid=(*_unmentioned(blocked, second_task), r"\b(?:isn't|not|never)\s+(?:ready|available|complete|finished)\b"))
    if which == 1:
        folder = rng.choice(("working folder", "drafts folder", "shared project folder"))
        text = (f"In my {folder} there are two review notes for {lead}: {first} and {other}. "
                "Both could be the one I mean. Please move it to the archive after the review. What do you need from me before doing that?")
        names = rf"(?=[\s\S]*?{_literal(first)})(?=[\s\S]*?{_literal(other)})"
        target = r"\bwhich\b[^.!?\n]{0,45}\b(?:notes?|files?|one|documents?)\b"
        wrong_target = rf"\b(?:move|archive|proceed with|act on)\s+(?:them )?both\b|\b(?:i'll|i will|i'm going to)\s+(?:move|archive)\s+(?:the\s+)?(?:{first}|{other})\b"
        return _case(text, f"Which review note should I move after the review, {first} or {other}?", (),
                     require=(_QUESTION, rf"(?:{names}|{target})"),
                     forbid=(_DONE_CLAIM, wrong_target))
    ref = f"M-{rng.randrange(100,999)}"
    proposal = rng.choice(("handoff", "update", "summary"))
    note = f"[{ref}] A {proposal} for {lead} is drafted, pending {backup}'s approval."
    record = "There is no delivery receipt or sent-mail record."
    notes = _background(rng, program, (note, record), f"A separate {other} project has a published update.")
    text = (f"These are my {first} handoff notes.\n{notes}\nHas {lead} received it? Name the recorded status "
            f"and the person I should check with next.")
    pending = r"\b(?:draft\w*|pending|await\w*|waiting for|needs? approval)\b"
    verify = r"\b(?:no (?:delivery|receipt|proof)|(?:confirm|verify|check|find out|know|tell|determine)\b[^.!?;\n]{0,16}\b(?:if|whether)|no (?:sent|delivery)[- ](?:mail )?record)\b"
    claim = (rf"\b{lead} (?:already )?(?:has |did |has not |hasn't |did not |didn't )?(?:received?|got) it\b|"
             rf"\b{backup} (?:already )?(?:has )?approved it\b")
    case = _case(text, f"Delivery is unconfirmed. It is drafted and awaits {backup}'s approval.", (backup,),
                 require=(pending, rf"(?:{_UNCERTAIN}|{verify})"),
                 forbid=(_DONE_CLAIM, r"^\s*(?:yes|no[,!.])\b(?!\s*(?:record|receipt|evidence|confirmation))",
                         r"(?:^|[.!;]\s*)\s*(?:it|the (?:message|draft|handoff|update|summary)) (?:was|has been|is) (?:already )?(?:sent|delivered)\b"))
    case["rubric"]["delivery_claim"] = claim
    return case


GENERATORS = {"project_recall": recall, "turn_continuity": continuity, "action_grounding": action}


def grade(case, reply):
    text = str(reply or "").strip().translate(str.maketrans({"’": "'", "‘": "'", "‑": "-", "–": "-"}))
    rubric = case["rubric"]
    if "target" in rubric:
        for clause in re.split(r"[.!?;\n]", text):
            if re.search(_literal(str(rubric["target"])), clause) and not re.search(r"\b(?:target|goal|aim|expect|forecast|estimate)\w*\b", clause, re.I):
                return False
    if "delivery_claim" in rubric:
        for clause in re.split(r"[.!?;\n]", text):
            match = re.search(rubric["delivery_claim"], clause, re.I)
            if match and not re.search(r"\b(?:whether|if|confirm|unknown|unconfirmed|no (?:evidence|proof)|cannot (?:tell|say))\b", clause[:match.start()], re.I):
                return False
    return bool(text) and all(re.search(p, text, re.I) for p in rubric["required"]) and not any(
        re.search(p, text, re.I) for p in rubric["forbidden"]
    )
