"""Measure the standard read-only benchmark tools, retaining only public fixture values."""

import asyncio
from dataclasses import replace
from time import perf_counter_ns

from violett.prime.actions import ActionError, ActionGateway, Arguments, Grant, Tool
from violett.prime.builtins import project_gateway, project_tools
from violett.prime.memory import Memory
from violett.prime.types import UserContext
from violett.prime.work import WorkStore

from . import lab_trace


def _public(name: str, args: Arguments) -> bool:
    # Called after gateway schema validation. A well-typed query can still
    # contain arbitrary model output. Restrict values to this fixture.
    if name == "search_notes":
        return str(args["query"]).casefold() in {
            "throughput",
            "throughput figures",
            "throughput rates",
            "units/hour",
        }
    if name == "read_note":
        return args["note_id"] in {"line", "multistep"}
    if name in {"add", "calculate"}:
        return all(number in (7, 23, 80, 100) for key, number in args.items() if key != "operation")
    return name == "project_state" and not args


def _measured(tool: Tool) -> Tool:
    async def invoke(user: UserContext, args: Arguments, step_id: str) -> str:
        current = lab_trace.current_turn()
        if not current:
            return await tool.invoke(user, args, step_id)
        current.tool_calls += 1
        start = perf_counter_ns()
        error = None
        try:
            return await tool.invoke(user, args, step_id)
        except (Exception, asyncio.CancelledError) as exc:
            error = (
                exc.code
                if isinstance(exc, ActionError)
                and exc.code
                in {
                    "division_by_zero",
                    "note_unavailable",
                    "invalid_arguments",
                }
                else "interrupted"
                if isinstance(exc, asyncio.CancelledError)
                else "tool_failed"
            )
            raise
        finally:
            elapsed = perf_counter_ns() - start
            current.add("tool", elapsed)
            fields = (
                {"arguments": dict(args)}
                if (not current.restricted and _public(tool.name, args))
                else {}
            )
            lab_trace.emit(
                "tool_executed",
                name=tool.name,
                execution=error is None,
                elapsed_ns=elapsed,
                error=error,
                **fields,
            )

    def verify(args: Arguments, value: str) -> bool:
        current = lab_trace.current_turn()
        if not current:
            return tool.verify(args, value)
        start = perf_counter_ns()
        verified = False
        try:
            verified = tool.verify(args, value)
            return verified
        finally:
            elapsed = perf_counter_ns() - start
            current.add("verification", elapsed)
            release = (
                verified is True
                and not current.restricted
                and _public(tool.name, args)
                and tool.name != "project_state"
                and lab_trace.safe_text(value)
            )
            lab_trace.emit(
                "tool_verified",
                name=tool.name,
                verified=verified is True,
                elapsed_ns=elapsed,
                **({"result": value} if release else {}),
            )

    return replace(tool, invoke=invoke, verify=verify)


def gateway(accounts: tuple[str, ...], memory: Memory, store: WorkStore) -> ActionGateway:
    if not lab_trace.active():
        return project_gateway(accounts, memory, store)
    tools = tuple(_measured(tool) for tool in project_tools(memory, store))
    grants = tuple(Grant(tool.name, tool.scopes) for tool in tools)
    return ActionGateway(tools, {uid: grants for uid in accounts})
