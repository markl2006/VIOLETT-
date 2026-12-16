"""Run with PYTHONPATH=src python -m benchmarks.lifecycle from the repository root.

Three simulated days use disposable two-account SQLite stores, a mock conversation
provider and a trusted in-process experiment fixture. Only the spawned host exits
abruptly. This checks recovery and accounting, not wall-clock availability, OS
confinement or model performance.
"""

import asyncio
import json
import multiprocessing
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from violett.prime.access import TestSessions, provision
from violett.prime.actions import ActionGateway, Arguments, Grant, Operation, Tool
from violett.prime.agenda import Goal
from violett.prime.attention import Action
from violett.prime.brain import BrainDependencies, PrimeBrain
from violett.prime.experiment_families import CONTEXT
from violett.prime.investigations import Exploration
from violett.prime.knowledge import KnowledgeMemory
from violett.prime.memory import Note
from violett.prime.routing import MockProvider, ModelRouter
from violett.prime.sandbox import Measurement, Trial
from violett.prime.snapshots import backup, restore
from violett.prime.types import BrainRequest, Status, UserContext
from violett.prime.work import SQLiteWorkStore

_ACCOUNTS = ("owner", "peer")
_LOSS = 73
_HOUR = 3600
_QUESTION = BrainRequest("Which gate do the freight trucks use?", project="shipping")


def _require(condition: bool, message: str) -> None:
    if not condition:
        raise RuntimeError(message)


class _Lab:
    """Use the real fixed scorers, with a deterministic interruption point and fixture costs."""

    def __init__(self) -> None:
        self.pause_on = ""
        self.started = asyncio.Event()
        self.calls: list[str] = []

    async def measure(self, trial: Trial) -> Measurement:
        self.calls.append(trial.op)
        if trial.op == self.pause_on:
            self.started.set()
            await asyncio.Event().wait()
        if trial.op == "observe":
            return Measurement(CONTEXT.observe(trial.seed), 1, 1, "fixture", trial.family)
        if trial.op == "evaluate":
            result = CONTEXT.evaluate(trial.seed, trial.candidate)
            return Measurement(result, 1, 1, "fixture", trial.family)
        if trial.op != "verify" or not trial.evaluation:
            raise ValueError("Expected a verification request")
        verified = CONTEXT.verify(trial.seed, trial.candidate, trial.evaluation)
        return Measurement(verified, 1, 1, "fixture", trial.family)


class _Host:
    def __init__(self, path: Path, hour: int) -> None:
        self.hour = hour
        self.sessions = TestSessions(_ACCOUNTS)
        self.key = self.sessions.issue("owner")
        self.peer = self.sessions.issue("peer")
        self.roots = provision(path, self.sessions)
        self.lab = _Lab()
        self.marker = self.roots["owner"] / "fixture.log"
        self.dispatched = asyncio.Event()
        self.memory = KnowledgeMemory(self.roots, clock=self.clock)
        tool = Tool(
            "mark",
            "Record one synthetic step",
            {},
            self.mark,
            lambda _, result: result == "recorded",
            operation=Operation.EXECUTE,
            side_effects="Append one entry to the disposable ledger",
        )
        self.brain = PrimeBrain(
            BrainDependencies(
                self.sessions,
                SQLiteWorkStore(self.roots),
                self.memory,
                ModelRouter((MockProvider(),)),
                ActionGateway((tool,), {"owner": (Grant("mark"),)}),
                exploration=Exploration(
                    frozenset({"owner"}),
                    ("pack_pairs",),
                    lab=self.lab,
                    quiet=lambda: self.hour % 24 >= 22 or self.hour % 24 < 7,
                    clock=self.clock,
                ),
            )
        )
        self.api = self.brain.investigations

    def clock(self) -> float:
        return self.hour * _HOUR

    async def mark(self, user: UserContext, args: Arguments, step_id: str) -> str:
        _require(user.uid == "owner", "Foreign dispatch")
        with self.marker.open("a", encoding="ascii") as log:
            log.write(step_id + "\n")
            log.flush()
            os.fsync(log.fileno())
        self.dispatched.set()
        # Leave this local effect unacknowledged when the child process dies.
        await asyncio.Event().wait()
        return "recorded"

    def approve(self, *, deadline: int = 110, calls: int = 5) -> str:
        goal = Goal(263, deadline * _HOUR, calls=calls, family="context")
        task = self.api.propose(self.key, goal)
        self.api.approve(self.key, task, 1)
        return task

    async def remember(self, credential: str, gate: str, prior: str = "") -> None:
        user = self.sessions.authenticate(credential)
        note = Note(
            gate,
            "fact",
            f"Freight trucks use gate {gate}.",
            f"log/{gate}",
            "shipping",
            supersedes=prior,
        )
        await self.memory.propose(user, note, key="freight_gate")
        await self.memory.approve(user, gate)

    async def ask(self, credential: str, gate: str) -> None:
        response = await self.brain.handle(credential, _QUESTION)
        _require(
            response.status is Status.SUCCEEDED
            and response.sources == (f"log/{gate}",)
            and response.text.endswith(f"gate {gate}."),
            "Unexpected memory, owner or answer",
        )


async def _before_restart(host: _Host) -> tuple[str, str]:
    await host.remember(host.key, "West")
    await host.remember(host.peer, "South")
    await host.ask(host.key, "West")
    host.hour = 21
    await host.remember(host.key, "North", prior="West")
    await host.ask(host.key, "North")
    await host.ask(host.peer, "South")

    # Advance the workflow ticket clock locally, without changing the system clock.
    with patch("violett.prime.workflow.time", host.clock):
        pending = await host.brain.handle(host.key, BrainRequest("/tool mark {}"))
        first = host.brain.inspect(host.key, pending.task_id)
        _require(first.status is Status.AWAITING_APPROVAL, "Missing consent boundary")
        host.hour = 22
        again = await host.brain.resume(host.key, first.id, approval=first.approval_id)
        _require(
            again.status is Status.AWAITING_APPROVAL and not host.marker.exists(),
            "Expired approval dispatched",
        )

    expiring = host.approve(deadline=23)
    quiet = await host.api.monitor(host.key)
    _require(quiet.reason == "quiet" and not host.lab.calls, "Quiet hours violated")
    host.hour = 32
    await host.api.monitor(host.key)
    _require(host.api.inspect(host.key, expiring).stop == "expired", "Stale authority")

    task = host.approve()
    host.lab.pause_on = "observe"
    async with asyncio.TaskGroup() as tasks:
        background = tasks.create_task(host.api.monitor(host.key))
        await asyncio.wait_for(host.lab.started.wait(), timeout=2)
        await host.ask(host.key, "North")
    paused = host.api.inspect(host.key, task)
    _require(
        background.result().action is Action.DEFER
        and paused.trace[-1].name == "paused"
        and paused.used == 1
        and not paused.observation,
        "Lost preemption checkpoint",
    )
    host.lab.pause_on = ""
    await host.api.run(host.key, steps=3)
    before = host.api.inspect(host.key, task)
    _require(before.next_action is Action.VERIFY and before.used == 3, "Missing evaluation")

    host.sessions.revoke(host.key)
    try:
        await host.api.monitor(host.key)
    except PermissionError:
        pass
    else:
        raise RuntimeError("Revoked session accepted")
    await host.brain.shutdown()
    _require(not host.brain.self_model(host.peer).accepting, "Admission still open")
    return task, first.id


def _child(path: Path, action: str) -> None:
    """Crash after dispatch and a concurrent research reservation, before either reply."""

    async def run() -> None:
        _require(multiprocessing.parent_process() is not None, "Expected a child host")
        host = _Host(path, 33)
        # A new process has no prior session. Obtain a fresh, session-bound preview.
        await host.brain.resume(host.key, action)
        ticket = host.brain.inspect(host.key, action).approval_id
        _require(bool(ticket), "Missing refreshed ticket")
        host.lab.pause_on = "verify"
        async with asyncio.TaskGroup() as tasks:
            tasks.create_task(host.api.monitor(host.key))
            await asyncio.wait_for(host.lab.started.wait(), timeout=2)
            tasks.create_task(host.brain.resume(host.key, action, approval=ticket))
            await asyncio.wait_for(host.dispatched.wait(), timeout=2)
            _require(host.brain.self_model(host.key).research_busy, "Verification not active")
            os._exit(_LOSS)

    asyncio.run(run())


def _interrupt(path: Path, action: str) -> None:
    process = multiprocessing.get_context("spawn").Process(target=_child, args=(path, action))
    process.start()
    try:
        process.join(15)
        _require(process.exitcode == _LOSS, f"Unexpected worker exit {process.exitcode}")
    finally:
        if process.is_alive():
            process.kill()
            process.join(5)
        process.close()


async def _recover(host: _Host, task: str, action: str) -> dict[str, int]:
    blocked = host.brain.inspect(host.key, action)
    _require(blocked.status is Status.BLOCKED and blocked.uncertain, "Unsafe action replay")
    try:
        await host.brain.resume(host.key, action)
    except ValueError:
        pass
    else:
        raise RuntimeError("Unacknowledged action was resumable")
    item = host.api.inspect(host.key, task)
    _require(
        item.used == 4 and item.next_action is Action.VERIFY and item.trace[-1].name == "reserved",
        "Wrong interrupted reservation",
    )
    await host.api.run(host.key)
    done = host.api.inspect(host.key, task)
    receipts = [e.name for e in done.trace if "cpu_ms" in e.data]
    _require(
        host.lab.calls == ["verify"]
        and done.verified
        and done.review == "pending"
        and done.used == done.goal.calls
        and receipts == ["observed", "evaluated", "verified"],
        "Lost evidence, duplicated a step or exceeded the lifetime budget",
    )
    exhausted = host.approve(calls=1)
    await host.api.run(host.key)
    limited = host.api.inspect(host.key, exhausted)
    _require(limited.stop == "budget_exhausted" and limited.used == 1, "Budget bypass")

    rounds = host.brain.self_model(host.key).model_rounds
    count = len(host.lab.calls)
    with patch.object(MockProvider, "stream") as provider:
        for _ in range(24):
            host.hour += 1
            _require((await host.api.monitor(host.key)).action is Action.IDLE, "Unexpected wake")
        provider.assert_not_called()
    idle = host.brain.self_model(host.key).model_rounds - rounds
    _require(not idle and count == len(host.lab.calls), "Idle work dispatched")
    await host.ask(host.key, "North")
    await host.ask(host.peer, "South")
    await host.remember(host.key, "East", prior="North")
    await host.ask(host.key, "East")
    effects = host.marker.read_text(encoding="ascii").splitlines()
    _require(effects == [f"{action}/0"], "Unexpected ledger entries")
    return {
        "simulated_hours": host.hour - 8,
        "idle_wakes": 24,
        "idle_model_rounds": idle,
        "reservations": done.used,
        "receipts": len(receipts),
        "unacknowledged_effects": len(effects),
        "exhausted_goal_calls": limited.used,
    }


async def exercise() -> dict[str, int]:
    with TemporaryDirectory() as tmp:
        root = Path(tmp)
        live = root / "live"
        task, action = await _before_restart(_Host(live, 8))
        await asyncio.to_thread(_interrupt, live, action)
        host = _Host(live, 56)
        report = await _recover(host, task, action)
        pending = host.approve()
        host.lab.pause_on = "observe"
        async with asyncio.TaskGroup() as tasks:
            tasks.create_task(host.api.monitor(host.key))
            await asyncio.wait_for(host.lab.started.wait(), timeout=2)
            await host.brain.shutdown()
        paused = host.api.inspect(host.key, pending)
        _require(paused.trace[-1].name == "paused" and paused.used == 1, "Missing shutdown pause")
        snapshot, destination = root / "backup", root / "restored"
        digest = await asyncio.to_thread(backup, host.roots, snapshot)
        await asyncio.to_thread(
            restore, snapshot, destination, expected_digest=digest, accounts=_ACCOUNTS
        )
        restored = _Host(destination, host.hour)
        retired = restored.api.inspect(restored.key, pending)
        _require(retired.stop == "restored" and retired.used == 1, "Unsafe restore")
        _require(restored.api.inspect(restored.key, task).verified, "Missing restored receipts")
        await restored.ask(restored.key, "East")
        await restored.brain.shutdown()
        return report


if __name__ == "__main__":
    print(json.dumps(asyncio.run(exercise()), sort_keys=True))
