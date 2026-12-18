"""Read-only project tools. The host selects the account and active project."""

import asyncio
import json
import operator
import re
from collections.abc import Callable
from fractions import Fraction
from itertools import islice

from .actions import ActionError, ActionGateway, Arguments, Grant, Tool, addition_tool
from .memory import Memory, Note
from .types import BrainRequest, Status, ToolCall, UserContext
from .work import WorkStore

_SEARCH_LIMIT = 4
_JOB_LIMIT = 16
_PREVIEW = 280
_READ_LIMIT = 3000
_NOTE_ID = re.compile(r"[\w-][\w.-]{0,127}")
_OPERATIONS = ("add", "subtract", "multiply", "divide", "percent_change")


def _json(data: object) -> str:
    return json.dumps(data, ensure_ascii=False, separators=(",", ":"), allow_nan=False)


async def _calculate(user: UserContext, args: Arguments, step_id: str) -> str:
    left, right = int(args["left"]), int(args["right"])
    operations: dict[str, Callable[[int, int], int | float]] = {
        "add": operator.add,
        "subtract": operator.sub,
        "multiply": operator.mul,
        "divide": operator.truediv,
        "percent_change": lambda a, b: (b - a) * 100 / a,
    }
    try:
        result = operations[str(args["operation"])](left, right)
    except ZeroDivisionError:
        raise ActionError("division_by_zero") from None
    return _json({**args, "result": result})


def _verify_calculation(args: Arguments, raw: str) -> bool:
    # Reconstruct the expected result in rational arithmetic before rounding.
    a, b = Fraction(int(args["left"])), Fraction(int(args["right"]))
    match args["operation"]:
        case "add":
            expected = a + b
        case "subtract":
            expected = a - b
        case "multiply":
            expected = a * b
        case "divide":
            expected = a / b
        case "percent_change":
            expected = (b / a - 1) * 100
        case _:
            return False
    parsed = json.loads(raw)
    number = parsed.pop("result")
    if parsed != args or type(parsed["left"]) is not int or type(parsed["right"]) is not int:
        return False
    if args["operation"] in ("divide", "percent_change"):
        return type(number) is float and number == float(expected)
    return type(number) is int and number == expected


def _terms(query: str) -> set[str]:
    words = set(re.findall(r"\w+", query.casefold()))
    if not words or len(query) > 256:
        raise ActionError("invalid_arguments")
    return words


def _note_record(note: Note, limit: int, start: int = 0) -> dict[str, object]:
    return {
        "id": note.id,
        "kind": note.kind,
        "source": note.source,
        "text": note.text[start : start + limit],
        "status": "inferred" if note.inferred else "confirmed",
        "truncated": len(note.text) > limit,
    }


def _valid_note(data: dict[str, object], limit: int) -> bool:
    if data.keys() != {"id", "kind", "source", "text", "status", "truncated"}:
        return False
    source, text, note_id = data["source"], data["text"], data["id"]
    return (
        isinstance(note_id, str)
        and _NOTE_ID.fullmatch(note_id) is not None
        and isinstance(data["kind"], str)
        and 0 < len(data["kind"]) <= 128
        and isinstance(source, str)
        and 0 < len(source) <= 512
        and source.isprintable()
        and isinstance(text, str)
        and 0 < len(text) <= limit
        and data["status"] in ("inferred", "confirmed")
        and type(data["truncated"]) is bool
        and (not data["truncated"] or len(text) == limit)
    )


def _matches(terms: set[str], record: dict[str, object]) -> bool:
    evidence = " ".join(str(record[key]) for key in ("id", "kind", "source", "text"))
    return not terms.isdisjoint(re.findall(r"\w+", evidence.casefold()))


def _verify_search(args: Arguments, raw: str) -> bool:
    value = json.loads(raw)
    notes = value["notes"]
    terms = _terms(str(args["query"]))
    return (
        value.keys() == {"notes", "more"}
        and type(value["more"]) is bool
        and isinstance(notes, list)
        and len(notes) <= _SEARCH_LIMIT
        and len({n["id"] for n in notes}) == len(notes)
        and all(_valid_note(n, _PREVIEW) and _matches(terms, n) for n in notes)
    )


def _verify_read(args: Arguments, raw: str) -> bool:
    note = json.loads(raw)
    return _valid_note(note, _READ_LIMIT) and note["id"] == args["note_id"]


def source_refs(call: ToolCall, result: str) -> tuple[str, ...]:
    """Extract provenance from verified note records only, never from their text."""
    if call.name == "read_note":
        return (json.loads(result)["source"],)
    if call.name == "search_notes":
        return tuple(note["source"] for note in json.loads(result)["notes"])
    return ()


def _verify_state(args: Arguments, raw: str) -> bool:
    value = json.loads(raw)
    jobs = value["jobs"]
    return (
        value.keys() == {"jobs", "more"}
        and type(value["more"]) is bool
        and isinstance(jobs, list)
        and len(jobs) <= _JOB_LIMIT
        and len({j["id"] for j in jobs}) == len(jobs)
        and all(
            j.keys() == {"id", "status"}
            and isinstance(j["id"], str)
            and 0 < len(j["id"]) <= 128
            and j["status"] in set(Status)
            for j in jobs
        )
    )


def project_tools(memory: Memory, store: WorkStore) -> tuple[Tool, ...]:
    async def search(user: UserContext, args: Arguments, step_id: str) -> str:
        query = str(args["query"])
        terms = _terms(query)
        notes = await memory.retrieve(user, BrainRequest(query, project=user.project))
        # The context retriever may include useful but unrelated profile records.
        matches: list[dict[str, object]] = []
        for note in notes:
            if note.project != user.project or not _NOTE_ID.fullmatch(note.id):
                continue
            record = _note_record(note, _PREVIEW)
            if not _matches(terms, record):
                # Long notes need a preview that includes the actual match.
                hit = next(
                    (m for m in re.finditer(r"\w+", note.text) if m[0].casefold() in terms), None
                )
                if not hit:
                    continue
                record = _note_record(note, _PREVIEW, min(hit.start(), len(note.text) - _PREVIEW))
            if len(matches) == _SEARCH_LIMIT:
                return _json({"notes": matches, "more": True})
            matches.append(record)
        return _json({"notes": matches, "more": False})

    async def read(user: UserContext, args: Arguments, step_id: str) -> str:
        note_id = str(args["note_id"])
        if not _NOTE_ID.fullmatch(note_id):
            raise ActionError("invalid_arguments")
        notes = await memory.retrieve(user, BrainRequest(note_id, project=user.project))
        matches = [n for n in notes if n.id == note_id and n.project == user.project]
        if len(matches) != 1:
            # Missing, ambiguous and out-of-scope records are indistinguishable.
            raise ActionError("note_unavailable")
        return _json(_note_record(matches[0], _READ_LIMIT))

    async def state(user: UserContext, args: Arguments, step_id: str) -> str:
        board = await asyncio.to_thread(store.board, user)
        scoped = (
            {"id": job.id, "status": job.status}
            for job in board
            if job.uid == user.uid and job.request.project == user.project
        )
        jobs = list(islice(scoped, _JOB_LIMIT + 1))
        return _json({"jobs": jobs[:_JOB_LIMIT], "more": len(jobs) > _JOB_LIMIT})

    notes_scope = frozenset({"notes.read"})
    return (
        addition_tool(),
        Tool(
            "search_notes",
            "Find project notes by keyword. Returns IDs, excerpts and sources.",
            {"query": str},
            search,
            _verify_search,
            scopes=notes_scope,
        ),
        Tool(
            "read_note",
            "Read a project note by its exact ID from search_notes.",
            {"note_id": str},
            read,
            _verify_read,
            scopes=notes_scope,
        ),
        Tool(
            "calculate",
            "Calculate with integers. For percent_change, left is the earlier observed "
            "value and right is the current observed value. Returns the signed percentage "
            "100 * (right - left) / left, expressed in percentage units. Use sourced values and report "
            "the returned percentage with its direction.",
            {"operation": _OPERATIONS, "left": int, "right": int},
            _calculate,
            _verify_calculation,
        ),
        Tool(
            "project_state",
            "List recent task IDs and statuses in the active project.",
            {},
            state,
            _verify_state,
            scopes=frozenset({"jobs.read"}),
        ),
    )


def project_gateway(accounts: tuple[str, ...], memory: Memory, store: WorkStore) -> ActionGateway:
    tools = project_tools(memory, store)
    grants = tuple(Grant(tool.name, tool.scopes) for tool in tools)
    return ActionGateway(tools, {uid: grants for uid in accounts})
