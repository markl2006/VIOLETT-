"""Fixed synthetic teaching examples. Their names and facts are separate from the scored case generators."""

# Each demonstration describes a solved problem and the requested result for the
# three challenge types in discovery_cases.SKILLS order. Versioned recipe keys
# reproduce exactly what the user reviewed, including after a hub restart.
_EXAMPLES = {
    "arithmetic": (
        ("For changing quantities, keep a physical and a reserved column. "
         "A library owns 20 passes, holds 5, receives 4, issues 2 free passes and puts 3 more on hold. "
         "Its physical column is 20 + 4 - 2 = 22. Its held column is 5 + 3 = 8.",
         ("The free count is 22 - 8 = 14.", "The physical count is 22.", "The reserved count is 8.")),
        ("Apply each change only to the balance it affects. A pool has 30 tickets with 6 on hold, so 24 are free. "
         "Picking up 2 free tickets leaves 22 free. Releasing 3 held tickets makes 25 free and leaves 3 on hold.",
         ("The free count is 25.", "The physical count is 25 + 3 = 28.", "The reserved count is 3.")),
    ),
    "memory": (
        ("Build a timeline for the requested object. A log lists Wednesday, the lens moved to Locker Red. "
         "Monday, it was in Blue. Tuesday, it went to Gold. A separate seal stayed in Silver.",
         ("The lens is now in Red.", "Before its last move the lens was in Gold.",
          "Ordering Monday, Tuesday and Wednesday gives Blue, Gold and finally Red.")),
        ("Track both objects through a swap. Initially the dial is in Drawer East and the clasp is in West. "
         "They swap drawers. Later the clasp moves to North. Finally the dial moves to South.",
         ("The dial ends in South.", "The dial was in West just before its final move.",
          "The dial's ordered positions are East, West, South. The clasp's move to North affects only the clasp.")),
    ),
    "schedule": (
        ("Find gaps after applying calendar edits. The office is open 13:00 to 15:00. "
         "A 13:00–13:30 booking is canceled and a 14:00–14:30 booking remains. "
         "The gaps are 13:00–14:00 and 14:30–15:00.",
         ("The earliest 30-minute start is 13:00.", "The latest 30-minute start is 14:30.",
          "A 60-minute meeting fits at 13:00. The last half hour is too short.")),
        ("Check both ends of the meeting. A room is open 10:00 to 12:00. "
         "Its first booking moves from 10:00–10:30 to 10:15–10:45. Another runs 11:30–12:00.",
         ("For 30 minutes the 10:00 gap is too short. The earliest start is 10:45.",
          "The last gap ends at 11:30, so the latest 30-minute start is 11:00.",
          "A 45-minute slot fits exactly between 10:45 and 11:30.")),
    ),
    "selection": (
        ("Filter before ranking offers. Ink costs 19 and takes 3 days, Wax costs 16 and takes 3 days, "
         "and Dye costs 26 and takes 1 day. All are available.",
         ("At a budget of 20, Ink and Wax tie for speed. The lower cost makes Wax the answer.",
          "With a 2-day deadline only Dye qualifies, so Dye is the cheapest eligible offer.",
          "With a budget of 20 the fastest offers tie at 3 days. The cheaper tied offer is Wax.")),
        ("Apply changes before comparing. Copper costs 12 and takes 6 days, Linen costs 19 and takes 2 days, "
         "and Glass costs 18 and takes 2 days. Glass sells out.",
         ("With a budget of 20, Linen is the fastest available offer.",
          "Within 4 days, only Linen is eligible, so choose Linen.",
          "Although Glass is cheaper on the 2-day tie, it is unavailable. Choose Linen.")),
    ),
    "format": (
        ("Resolve updates before arranging fields. A record for a lamp has label L8, count 6 and state new. "
         "The count is corrected to 4 and state changes to done.",
         ("Label, state, count joined by / gives L8/done/4.",
          "Count, label, state joined by / gives 4/L8/done.",
          "State, label, count joined by | gives done|L8|4. Preserve the actual separator and case requested.")),
        ("Fill only the slots named in the request. A pen has label P2, state inked and count 3. "
         "It is relabeled P4. A different pad has count 9.",
         ("Label, state, count joined by / gives P4/inked/3.",
          "Count, state, label joined by / gives 3/inked/P4.",
          "Label, count, state joined by ~ gives P4~3~inked.")),
    ),
}


def example_strategy(skill, challenge_index, example_seed):
    variant = example_seed % len(_EXAMPLES[skill])
    lead, outcomes = _EXAMPLES[skill][variant]
    key = f"discovery.example.v1.{skill}.{challenge_index}.{variant}"
    text = (
        f"Illustrative example for this kind of question. {lead} {outcomes[challenge_index - 1]} "
        "Use the current question's facts and requested format in your reply."
    )
    return key, text


EXAMPLE_RULES = dict(
    example_strategy(skill, challenge, variant)
    for skill, examples in _EXAMPLES.items() for challenge in (1, 2, 3) for variant in range(len(examples))
)
