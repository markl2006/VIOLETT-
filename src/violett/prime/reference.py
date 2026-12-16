"""The narrow, source-backed project reference procedure."""

import json
import re
from dataclasses import replace

from .memory import Memory
from .types import BrainRequest, UserContext
from .work import Job

REFERENCE = "project_reference"
PATH = ("search_notes", "read_note")
_REQUEST = re.compile(
    r"(?:find|retrieve|look up|what is) (?:the )?reference for ([a-z][a-z0-9]{2,31})"
    r"(?: in (?:the )?(?:project )?notes)?[?.]?",
    re.ASCII | re.IGNORECASE,
)
_FIELD = re.compile(r"^Reference ([A-Z][A-Z0-9-]{2,39})$", re.MULTILINE)


def subject(request: BrainRequest) -> str:
    match = _REQUEST.fullmatch(request.text.strip()) if request.project else None
    return match[1].casefold() if match else ""


def verified_reference(job: Job) -> None:
    """Require a unique, complete record selected from an earlier verified search."""
    key = subject(job.request)
    steps = [s for s in job.dialogue.steps if s.result]
    if not key or tuple(s.call.name for s in steps) != PATH:
        raise ValueError("Expected a reference search and read")
    search, read = steps
    try:
        results = json.loads(search.result)
        (preview,) = results["notes"]
        note = json.loads(read.result)
        (reference,) = _FIELD.findall(note["text"])
        if (
            search.round < read.round
            and not results["more"]
            and str(search.call.arguments["query"]).casefold() == key
            and read.call.arguments["note_id"] == preview["id"] == note["id"]
            and note["source"] == preview["source"]
            and note["source"] in job.sources
            and preview["status"] == note["status"] == "confirmed"
            and not note["truncated"]
            and note["text"].startswith(preview["text"])
            and note["text"].splitlines()[0].casefold() == f"record {key}"
            and len(re.findall(r"^Reference\b", note["text"], re.MULTILINE | re.IGNORECASE)) == 1
            and len(re.findall(r"^Record\b", note["text"], re.MULTILINE | re.IGNORECASE)) == 1
            and job.reply == f"{reference} [{note['source']}]"
        ):
            return
    except (KeyError, IndexError, ValueError, TypeError, AttributeError):
        pass
    raise ValueError("The requested reference lacks a matching confirmed source")


async def current_reference(user: UserContext, job: Job, memory: Memory) -> bool:
    """Re-resolve each original witness in today's authenticated, corrected view."""
    record = json.loads(job.results[-1])
    request = BrainRequest(record["id"], project=job.request.project)
    notes = await memory.retrieve(replace(user, project=request.project), request)
    matches = [n for n in notes if n.id == request.text and n.project == request.project]
    return (
        len(matches) == 1
        and not matches[0].inferred
        and matches[0].source == record["source"]
        and matches[0].text == record["text"]
        and matches[0].kind == record["kind"]
    )
