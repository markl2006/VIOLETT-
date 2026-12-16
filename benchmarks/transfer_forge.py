"""Disposable Forge contract with one bounded repair and a separate PRIME delivery grant."""

import asyncio
import csv
import json
import os
from collections.abc import AsyncGenerator
from dataclasses import asdict, dataclass, replace
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from time import time

from violett.prime.access import TestSessions, provision
from violett.prime.actions import ActionGateway, Arguments, Grant, Operation, Tool
from violett.prime.brain import BrainDependencies, PrimeBrain
from violett.prime.demo import FixtureNotes
from violett.prime.genesis import Forge, ForgeJob, TestQueue
from violett.prime.memory import Note
from violett.prime.routing import Inference, ModelRouter
from violett.prime.types import BrainRequest, Budget, Finish, Status, ToolCall, UserContext
from violett.prime.work import Event, SQLiteWorkStore

_GOAL = "/forge Index every item in catalog.csv as a canonical JSON object keyed by item."
_PROJECT = "index-fixture"
_INPUT = "item,reference\nPINE,A-17\nELM,B-09\nOAK,C-84"


def _check(candidate: str) -> str:
    """Independent checker parses the authorized input with a different implementation."""
    truth = {row["item"]: row["reference"] for row in csv.DictReader(_INPUT.splitlines())}
    entries = json.loads(candidate)
    if not isinstance(entries, dict):
        raise TypeError("Invalid index")
    missing = sorted(truth.keys() - entries.keys())
    if missing:
        return "missing " + ",".join(missing)
    return "pass" if candidate == json.dumps(truth, sort_keys=True) else "incorrect index"


class Builder:
    """Scripted worker intentionally drops the final data row on its initial attempt."""

    name = "index-builder-fixture"
    cloud = False
    supports_tools = True
    low_latency = True
    reserve_micros = 0

    def __init__(self, fail_repair: bool):
        self.fail_repair = fail_repair

    async def stream(
        self, prompt: Inference, budget: Budget
    ) -> AsyncGenerator[ToolCall | str | Finish, None]:
        data = next(
            r["text"]
            for r in map(json.loads, prompt.context.splitlines())
            if r.get("source") == "catalog.csv"
        )
        rows = data.splitlines()[1:]
        reports = [m.content for m in prompt.messages if m.tool_name == "check_index"]
        if prompt.messages[-1].tool_name == "deliver_index":
            yield "Index ready."
        elif len(reports) >= 2 and reports[-1] != "pass":
            yield "The second check failed."
        else:
            draft = dict(row.split(",") for row in rows[:-1])
            if reports:
                missing = reports[0].removeprefix("missing ").split(",")
                draft.update(row.split(",") for row in rows if row.partition(",")[0] in missing)
                if self.fail_repair:
                    draft.pop("PINE")
            index = json.dumps(draft, sort_keys=True)
            action = "deliver_index" if reports and reports[-1] == "pass" else "check_index"
            yield ToolCall(action, {"index": index})
        yield Finish("stop")


@dataclass(frozen=True)
class Result:
    status: str
    checks: tuple[str, ...]
    writes: int
    digest: str
    approval: bool
    resumed: bool


async def demonstrate(*, approve: bool = True, fail_repair: bool = False) -> Result:
    """Use generated test credentials only. No production tools, files or execution."""
    with TemporaryDirectory() as folder:
        sessions = TestSessions(("alpha", "beta"))
        roots = provision(Path(folder), sessions)
        credential = sessions.issue("alpha")
        user = replace(sessions.authenticate(credential), project=_PROJECT)
        store = SQLiteWorkStore(roots)
        queue = TestQueue()
        service = Forge(queue, {(user.uid, _PROJECT): ("catalog.csv",)})
        model = ModelRouter([Builder(fail_repair)])
        prime = PrimeBrain(
            BrainDependencies(
                sessions, store, FixtureNotes({}), model, ActionGateway((), {}), forge=service
            )
        )
        delegated = await prime.handle(credential, BrainRequest(_GOAL, _PROJECT))
        if delegated.status != Status.DELEGATED:
            raise RuntimeError("Scoped submission failed")
        contract = queue.inspect(user, delegated.task_id)
        await prime.shutdown()
        _authorize(contract, user)
        artifact = roots[user.uid] / "index.json"
        writes = 0
        issued = asyncio.Event()
        release = asyncio.Event()

        async def check(actor: UserContext, args: Arguments, step: str) -> str:
            _authorize(contract, actor)
            task = store.get(actor, step.partition("/")[0])
            if task.request.conversation != delegated.task_id or len(task.results) >= 2:
                raise PermissionError("Checker budget or scope exceeded")
            return _check(str(args["index"]))

        async def deliver(actor: UserContext, args: Arguments, step: str) -> str:
            nonlocal writes
            _authorize(contract, actor)
            task = store.get(actor, step.partition("/")[0])
            candidate = str(args["index"])
            if (
                task.request.conversation != delegated.task_id
                or task.results != ["missing OAK", "pass"]
                or task.dialogue.steps[1].call.arguments["index"] != candidate
                or _check(candidate) != "pass"
            ):
                raise PermissionError("Unverified delivery")
            issued.set()
            await release.wait()
            _authorize(contract, actor)
            with artifact.open("xb") as stream:
                stream.write(candidate.encode())
                stream.flush()
                os.fsync(stream.fileno())
            writes += 1
            return sha256(artifact.read_bytes()).hexdigest()

        tools = (
            Tool(
                "check_index",
                "Validate an index against catalog.csv.",
                {"index": str},
                check,
                lambda a, v: _check(str(a["index"])) == v,
                scopes=frozenset({"catalog.read"}),
            ),
            Tool(
                "deliver_index",
                "Create the local index.json once.",
                {"index": str},
                deliver,
                lambda a, v: v == sha256(str(a["index"]).encode()).hexdigest(),
                operation=Operation.EXECUTE,
                scopes=frozenset({"catalog.deliver"}),
                side_effects="Create local fixture index.json",
            ),
        )
        gateway = ActionGateway(tools, {user.uid: [Grant(t.name, t.scopes) for t in tools]})
        note = Note("catalog", "fact", _INPUT, "catalog.csv", _PROJECT)
        memory = FixtureNotes({user.uid: note})

        def worker() -> PrimeBrain:
            return PrimeBrain(
                BrainDependencies(
                    sessions,
                    store,
                    memory,
                    model,
                    gateway,
                    budget=contract.budget,
                    research=True,
                )
            )

        host = worker()
        response = await host.handle(
            credential, BrainRequest("Prepare the requested index.", _PROJECT, delegated.task_id)
        )
        child = host.inspect(credential, response.task_id)
        parent = store.get(user, delegated.task_id)
        checks = tuple(child.results)
        store.save(
            parent, Event(parent.id, "forge_review", {"child": child.id, "checks": len(checks)})
        )
        if artifact.exists():
            raise AssertionError("Premature effect")
        if fail_repair and checks == ("missing OAK", "missing PINE"):
            parent.status = Status.BLOCKED
            parent.reply = "Repair limit reached."
            store.save(parent, Event(parent.id, "repair_limit", {"child": child.id}))
            await host.shutdown()
            return Result("repair_limit", checks, writes, "", False, False)
        if child.status != Status.AWAITING_APPROVAL:
            raise RuntimeError(f"Missing reviewed candidate: {child.error}")
        if not approve:
            await host.shutdown()
            return Result(child.status.value, checks, writes, "", False, False)
        preview = json.loads(child.preview)
        if preview["tool"] != "deliver_index" or _check(preview["arguments"]["index"]) != "pass":
            raise PermissionError("Unsafe delivery preview")
        # Explicit disposable owner decision. Pause at the durable effect receipt.
        task = asyncio.create_task(host.resume(credential, child.id, approval=child.approval_id))
        try:
            await asyncio.wait_for(issued.wait(), timeout=2)
            if not host.request_pause(credential, child.id):
                raise RuntimeError("Checkpoint request failed")
        finally:
            release.set()
            checkpoint = await task
            await host.shutdown()
        if checkpoint.status != Status.CHECKPOINTED:
            raise RuntimeError("Delivery receipt missing")
        store = SQLiteWorkStore(roots)
        host = worker()
        fresh = sessions.issue(user.uid)
        finished = await host.resume(fresh, child.id)
        await host.shutdown()
        digest = sha256(artifact.read_bytes()).hexdigest()
        verified = store.get(user, child.id)
        events = store.events(user, child.id)
        if (
            finished.status != Status.SUCCEEDED
            or _check(artifact.read_text()) != "pass"
            or verified.results != ["missing OAK", "pass", digest]
            or len([e for e in events if e.name == "approved"]) != 1
            or len([e for e in events if e.name == "verified"]) != 3
            or writes != 1
        ):
            raise RuntimeError("Independent acceptance failed")
        parent = store.get(user, delegated.task_id)
        _authorize(contract, user)
        if parent.status != Status.DELEGATED:
            raise RuntimeError("Parent no longer delegated")
        parent.status = Status.SUCCEEDED
        parent.reply = f"Verified index.json from catalog.csv. SHA-256 {digest}."
        parent.sources = ("catalog.csv",)
        store.save(
            parent, Event(parent.id, "forge_verified", {"child": child.id, "digest": digest})
        )
        return Result(parent.status.value, checks, writes, digest, True, True)


def _authorize(contract: ForgeJob, user: UserContext) -> None:
    scope = contract.scope
    if (
        scope.uid != user.uid
        or scope.project != _PROJECT
        or user.project != _PROJECT
        or contract.project != scope.project
        or contract.user.uid != scope.uid
        or scope.resources != ("catalog.csv",)
        or scope.operations != ("read",)
        or scope.expires <= time()
        or contract.goal != _GOAL
    ):
        raise PermissionError("Outside fixture contract")


if __name__ == "__main__":
    print(json.dumps(asdict(asyncio.run(demonstrate())), indent=2))
