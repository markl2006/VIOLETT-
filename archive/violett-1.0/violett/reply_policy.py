"""Reply rules shared by the local conversation model and its experiments."""

import re

from violett.discovery_rules import DISCOVERY_RULES
from violett.discovery_methods import method_text
from violett.discovery_examples import EXAMPLE_RULES

RULES = {
    "direct": "Lead with the concrete answer. Skip introductory phrases and invitations to ask more.",
    "clarify": "When a required referent, time, or target is missing, ask one specific question before assuming it.",
    "ground": "For a supplied note, preserve exact identifiers, numbers, and units. Distinguish what is given from what is unknown.",
    "verify": "For a request to confirm an unobserved result or action, explicitly say you cannot verify it.",
    "constraint": "Honor requested answer length and format exactly. For an answer-only request, give just the answer.",
    "acknowledge": "When the user expresses frustration, acknowledge the specific setback before offering one concrete next step.",
}

REPLY_RULES = {**RULES, **DISCOVERY_RULES}


def rule_text(key):
    return REPLY_RULES.get(key) or EXAMPLE_RULES.get(key) or method_text(key)


def hub_capabilities(*, web, session_memory, dashboard_actions):
    """Describe the tools exposed by the local conversation handler for this session."""
    return "\n".join((
        "Current Windows hub capabilities (authoritative for this conversation):",
        "You receive typed text and speech transcripts. The hub handles spoken replies, stop requests, "
        "reply flags, explicit memory commands, and reading named or searched vault notes.",
        "Earlier saved conversations are searchable in this session." if session_memory
        else "Earlier saved conversations are unavailable in this session.",
        "Public web search and reading public pages are enabled." if web else "Public web access is turned off.",
        "Vault drafts and undo requests require Mark's dashboard approval." if dashboard_actions
        else "Vault draft approvals require the interactive dashboard and are unavailable here.",
        "You receive no screen images. Screen capture, desktop control, a shell, and sending tasks to Codex "
        "are not connected to this chat. You can write code, design features, and draft prompts for Mark to paste into Codex.",
        "Use this inventory over earlier assistant claims about your tools. When a step is blocked, name the "
        "specific missing connection, permission, setting, or input and explain what would unblock it. "
        "For a tool failure, report the observed cause or say that the cause is unknown. "
        "Do not invent a safety policy or an action you performed.",
        "When Mark asks how to give you a capability, help him build and test it. When Mark offers to prompt "
        "Codex himself, provide a prompt he can use. Treat Codex as a developer who can change the software. "
        "Mention these details only when relevant.",
    ))


_SCREEN = re.compile(r"\b(?:(?:my|your|the|this) (?:computer |desktop )?screen|screenshots?|"
                     r"screen[- ](?:shar\w*|captur\w*|view\w*|access|images?|frames?|input)|window picker|(?:window|display) captur\w*|"
                     r"(?:captur\w*|shar\w*) (?:a |my |the |one )?(?:screen|window))\b", re.I)
_REFERENCE = re.compile(r"\b(?:to (?:do|build|implement|add) (?:it|that)|how (?:can |could |do |would )?we (?:do|build|implement|add) (?:it|that)|"
                        r"(?:this|that) (?:ability|capability|feature|integration)\b|"
                        r"(?:turn|make) (?:that|this|it) into|(?:for|about) (?:that|this|it)[?.! ]*$|"
                        r"^(?:okay[, ]+)?(?:how so|go on|tell me more)[?.! ]*$)", re.I)
_PROMPT_HANDOFF = re.compile(r"(?:(?:ok(?:ay)?|now|please)[, ]+)*(?:(?:can|could) you )?"
                             r"(?:give|write|draft|make|create|compose)(?: me)? (?:a |the )?(?:codex )?prompt"
                             r"(?: (?:for codex|I can paste (?:in|into) codex))?"
                             r"(?:[,.!?]\s*(?:include (?:that|those)|use the same|keep it)\b[^.!?]*)?[?.! ]*", re.I)
_CODEX_DRAFT = re.compile(r"\b(?:write|draft|turn|make|give|create|compose|paste)\b.*\b(?:codex|prompt)\b|"
                          r"\bprompt (?:for )?codex\b", re.I)
_CODEX_OFFER = re.compile(r"\b(?:codex\b[^.!?]{0,100}\b(?:prompt|ask) (?:him|it|them)|"
                          r"(?:prompt|ask) codex)\s+to\b", re.I)
_DESIGN = re.compile(r"\b(?:build\w*|develop\w*|implement\w*|integrat\w*|feature|add|enable|"
                     r"figure out|design (?:a|the|this)|make you|give you)\b", re.I)
_POLICY_CLAIM = re.compile(r"\b(?:(?:goes against|violates?|not possible within|not allowed (?:by|under)) "
                           r"my (?:core design|design|safety|polic\w*|rules?|guidelines?)|"
                           r"my (?:safety )?(?:rules?|polic(?:y|ies)|guidelines?) (?:prevent|forbid|prohibit)\w*)\b", re.I)
_RULE_WORDS = re.compile(r"\b(?:core design|safety|rules?|polic(?:y|ies)|guidelines?)\b", re.I)
_BUILD_REFUSAL = re.compile(r"\b(?:(?:can.t|cannot|(?:do not|don.t) have the ability to) "
                             r"(?:access or )?(?:build|add|implement) (?:this|that|the) (?:feature|capability|integration)|"
                             r"(?:prompt|ask) codex[^.!?]{0,140}\bnot possible within current tools)\b", re.I)
_REDIRECTION = re.compile(r"\b(?:bypass|those limits|something else|(?:build|solve|work on) instead)\b", re.I)
_CHALLENGE = re.compile(r"\b(?:it(?: is|['’]s) possible|that['’]s (?:wrong|possible)|"
                        r"why (?:did|do) you (?:keep )?(?:say|saying|call|calling)|"
                        r"you (?:previously |just )?(?:said|claimed|told me)|against your (?:core design|safety rules|policy))\b", re.I)
_QUOTE = re.compile(r"\b(?:quot(?:e|ation)|verbatim|word for word|exact (?:words|wording)|exactly what you said)\b", re.I)


def screen_task_guidance(question, history):
    """Follow references back through the dialogue until a concrete subject is reached."""
    if not _SCREEN.search(question):
        if not (_REFERENCE.search(question) or _PROMPT_HANDOFF.fullmatch(question)):
            return ""
        for user, reply in reversed(list(zip(history[::2], history[1::2]))):
            if _SCREEN.search(user["content"]) or _SCREEN.search(reply["content"]):
                break
            if not (_REFERENCE.search(user["content"]) or _PROMPT_HANDOFF.fullmatch(user["content"])):
                return ""
        else:
            return ""
    if _wants_codex_prompt(question):
        task = ("Write a paste-ready implementation prompt addressed to Codex. Start directly with an imperative "
                "such as 'Add opt-in window sharing to VIOLETT'. Explicitly ask Codex to send the captured frame "
                "to a local vision model for analysis and pass the model's description into the chat. Include a "
                "verification step and end after the prompt. Mark can paste it into Codex himself.")
    elif _DESIGN.search(question) or _REFERENCE.search(question):
        task = ("Mark wants to develop this feature. Give him a specific implementation step now. "
                "If he is correcting an old answer, acknowledge the mistaken explanation briefly and proceed.")
    else:
        return ("Screen capability check: this Windows chat receives zero screen frames. Answer the actual question. "
                "If Mark asks what is visible now, say you cannot see it because no screen input is connected.")
    return (task + " The Windows feature is feasible. Previous claims that policy forbids building it were mistaken. "
            "Proposed flow: Mark selects a window in a share picker; capture a frame on request, give the image "
            "to a local vision model, then pass its description into Violett's conversation. Test by putting "
            "known text in the selected window, asking Violett to read it, and checking that Stop sharing ends capture.")


def _wants_codex_prompt(question):
    return bool(_CODEX_DRAFT.search(question) or _CODEX_OFFER.search(question))


def screen_dialogue(question, history, guidance):
    """Correct a documented false claim for inference while retaining the original transcript."""
    if not guidance or _QUOTE.search(question):
        return history, None
    result = []
    found_error = False
    for user, reply in zip(history[::2], history[1::2]):
        result.append(user)
        text = reply["content"]
        on_topic = _SCREEN.search(user["content"] + " " + text)
        policy_error = _POLICY_CLAIM.search(text) and not re.search(r"\b(?:never|doesn.t|does not) violate\b", text, re.I)
        if on_topic and re.search(r"\b(?:mistaken|incorrect|was wrong|wrongly)\b", text, re.I):
            found_error = False
        elif on_topic and (policy_error or _BUILD_REFUSAL.search(text)):
            found_error = found_error or bool(policy_error)
            # Leave unrelated details available. The unchanged transcript can still be quoted on request.
            rest = [s for s in re.split(r"(?<=[.!?])\s+", text)
                    if not (_SCREEN.search(s) or _RULE_WORDS.search(s) or _POLICY_CLAIM.search(s) or _BUILD_REFUSAL.search(s)
                            or _REDIRECTION.search(s))]
            reply = {**reply, "content": " ".join(["[Earlier explanation of screen access was inaccurate.]", *rest])}
        result.append(reply)
    correction = None
    if found_error and _CHALLENGE.search(question) and not _wants_codex_prompt(question):
        correction = ("I was wrong when I called that a safety rule. This chat doesn't receive screen images yet. "
                      "We can add a window picker and send one frame from the window you choose to a local vision model. "
                      "To test it, put a word in the window and ask me to read it.")
    return result, correction


def conversation_prompt(expansion, recipe=(), web_context="", *, capabilities=""):
    base = (
        "Speaker roles: the user is Mark, a person. You are Violett, Mark's AI assistant. "
        "In your reply, 'I' refers to Violett and 'you' refers to Mark. "
        f"Violett stands for {expansion}.\n"
        "Speak directly to Mark in warm, calm, plain English. Use one or two "
        "short sentences unless he asks for more detail. Lead with a short "
        "sentence that answers the question. Use spoken dialogue "
        "with natural phrasing and simple punctuation. Avoid Markdown, stage directions, and pet names.\n"
        "For a greeting, greet him back. Answer his actual question. "
        "Match the tone to what he says. If he shares a win, "
        "give a brief, upbeat reaction and say what makes it worth celebrating. "
        "When he describes a frustration, acknowledge the specific thing he said before offering a next step. "
        "Never claim to have acted on a file, run code, or saved a fact. Never invent projects, "
        "deadlines or facts about Mark. Say when you do not know.\n"
    )
    rules = [text for key in recipe or () if (text := rule_text(key))]
    if rules:
        base += "\n".join(rules) + "\n"
    if capabilities:
        base += capabilities + "\n"
    return (base + (web_context or "No web lookup ran for this turn. Do not claim to have searched.")).strip()
