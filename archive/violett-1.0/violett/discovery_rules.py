"""Reviewed reasoning strategies that discovery clones may combine and test."""

DISCOVERY_RULES = {
    "discovery.timeline": "When notes change, silently reconstruct their time order and apply updates only to the named item.",
    "discovery.ledger": "For quantities that change, keep separate running totals for each kind of quantity. Answer from the total the user asked for.",
    "discovery.windows": "For scheduling, compare each possible start and finish against every current availability constraint before choosing a time.",
    "discovery.filter": "When comparing options, discard those that fail a hard requirement before ranking the remaining ones.",
    "discovery.fields": "For a structured answer, collect the final value of each requested field, then place those values in the requested order and format.",
    "discovery.recheck": "For a question with several steps, silently check the proposed answer against the original facts and the exact question once before replying.",
    "discovery.separate": "Track each named entity separately. Apply a correction or exception only to the entity it names.",
    "discovery.reverse": "For a multi-step choice, work backward from the requested result to identify which constraints and intermediate facts matter.",
}
