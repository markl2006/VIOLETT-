"""Bounded synthetic scaling and durable transaction measurements, without model I/O."""

import argparse
import asyncio
import json
import platform
import sqlite3
import sys
import tracemalloc
from contextlib import ExitStack, closing
from dataclasses import asdict
from math import ceil
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter_ns
from types import TracebackType
from typing import Any, Literal
from unittest.mock import patch

from benchmarks.profile_runtime import Trace, _wrap
from benchmarks.restart_soak import run
from violett.prime.access import TestSessions, provision
from violett.prime.actions import ActionGateway
from violett.prime.agenda import Goal
from violett.prime.brain import BrainDependencies, PrimeBrain
from violett.prime.context import retrieve
from violett.prime.investigations import Exploration
from violett.prime.knowledge import KnowledgeMemory
from violett.prime.memory import Note, VaultMemory
from violett.prime.planning import Plan, Route
from violett.prime.routing import MockProvider, ModelRouter
from violett.prime.types import BrainRequest, Budget, Intent, Status
from violett.prime.work import Event, Job, SQLiteWorkStore


async def restarts(cycles: int) -> dict[str, Any]:
    """Observe the actual commit boundary. Leave the database's durability settings intact."""
    trace = Trace()
    open_db = sqlite3.connect
    settings: dict[str, Any] = {}

    class TimedConnection(sqlite3.Connection):
        def __exit__(
            self,
            kind: type[BaseException] | None,
            error: BaseException | None,
            tb: TracebackType | None,
            /,
        ) -> Literal[False]:
            writing = self.in_transaction and kind is None
            start = perf_counter_ns()
            result = super().__exit__(kind, error, tb)
            if writing:
                trace.record("transaction_exit", start)
            return result

    def measured(*args: Any, **kwargs: Any) -> sqlite3.Connection:
        db = open_db(*args, **kwargs, factory=TimedConnection)
        if not settings:
            for name in ("journal_mode", "synchronous", "page_size"):
                settings[name] = db.execute(f"PRAGMA {name}").fetchone()[0]
        return db

    with ExitStack() as stack:
        stack.enter_context(patch.object(sqlite3, "connect", measured))
        for name in ("__init__", "_connect", "save", "get", "recent", "pending", "events"):
            _wrap(stack, trace, SQLiteWorkStore, name, name)
        start = perf_counter_ns()
        result = await run(cycles, 313)
        trace.record("overall", start)
    if result["passed"] != cycles or not trace.calls["transaction_exit"]:
        raise RuntimeError(f"Unverified restart trial: {result['failures']}")
    return {
        "outcomes": result,
        "sqlite": settings,
        "calls": dict(trace.calls),
        "inclusive_ms": {k: round(v / 1e6, 3) for k, v in trace.ns.items()},
    }


def _seed(root: Path, count: int, store: SQLiteWorkStore, job: Job) -> None:
    """Bulk-load only disposable fixture data. All measured operations use host APIs."""
    with closing(sqlite3.connect(root / "db/knowledge.sqlite3")) as db, db:
        for i in range(count):
            note = Note(
                f"parcel{i}",
                "fact",
                f"Delivery slip {i} confirms batch {i * 17}.",
                f"ledger/{i}",
                f"team{i % 20}",
            )
            db.execute(
                "INSERT INTO items VALUES (?,?, '',1,1,NULL,1)",
                (note.id, json.dumps(asdict(note))),
            )
        db.execute("UPDATE owner SET revision=1")
    with closing(sqlite3.connect(root / "db/prime.sqlite3")) as db, db:
        for i in range(count):
            job.id = f"task{i}"
            job.reply = f"Recorded delivery slip {i}."
            store._write(db, job, Event(job.id, "succeeded", {}, i + 1))
            store._append(db, job.uid, Event("task0", "sample", {"sample": i}, i + 1))
    if sys.platform != "win32":
        for i in range(count):
            (root / "vault/Prime" / f"crate{i}.md").write_text(
                f"---\nid: crate{i}\ntype: fact\nsource: user\nproject: team{i % 20}\n---\n"
                f"Inventory crate {i} is on shelf {i % 53}.",
                encoding="utf-8",
            )


async def scale(count: int, repeats: int) -> dict[str, Any]:
    if not (20 <= count <= 10000 and 1 <= repeats <= 20):
        raise ValueError("Use 20 to 10000 records and 1 to 20 repetitions")
    with TemporaryDirectory() as base:
        sessions = TestSessions(("left", "right"))
        roots = provision(Path(base), sessions)
        token = sessions.issue("left")
        user = sessions.authenticate(token)
        store = SQLiteWorkStore(roots)
        memory = KnowledgeMemory(roots)
        vault = VaultMemory(roots) if sys.platform != "win32" else None
        request = BrainRequest("parcel0", "team0")
        plan = Plan(Intent.QUESTION, Route.ANSWER, "Find the record")
        history = Job(user.uid, request, plan, Budget(), status=Status.SUCCEEDED)
        _seed(roots[user.uid], count, store, history)
        host = PrimeBrain(
            BrainDependencies(
                sessions,
                store,
                memory,
                ModelRouter([MockProvider()]),
                ActionGateway([], {}),
                exploration=Exploration(frozenset({user.uid}), clock=lambda: 1.0),
            )
        )
        pending = min(32, count // 20)
        for i in range(pending):
            host.investigations.propose(token, Goal(i, 10000))
        if vault:
            await vault.revision(user, request)
        trace = Trace()
        for _ in range(repeats):
            start = perf_counter_ns()
            notes = await memory.retrieve(user, request)
            trace.record("knowledge", start)
            if (
                not notes
                or notes[0].id != "parcel0"
                or any(n.project != request.project for n in notes)
            ):
                raise RuntimeError("Knowledge scope or ranking failure")
            if vault:
                start = perf_counter_ns()
                await vault.revision(user, request)
                trace.record("vault_revision", start)
                start = perf_counter_ns()
                local = await vault.retrieve(user, request)
                trace.record("vault_retrieve", start)
                if len(local) != ceil(count / 20):
                    raise RuntimeError("Unexpected vault count")
            start = perf_counter_ns()
            recent = store.recent(user, request)
            trace.record("recent", start)
            start = perf_counter_ns()
            timeline = store.events(user, "task0")
            trace.record("timeline", start)
            start = perf_counter_ns()
            agenda = host.investigations.agenda(token)
            trace.record("agenda", start)
            if len(recent) != 20 or len(timeline) != count + 1 or len(agenda) != pending:
                raise RuntimeError("Unverified work projection")
            job = Job(user.uid, request, plan, Budget())
            start = perf_counter_ns()
            await retrieve(user, job, memory, store, host.deps.actions, host.deps.personality)
            trace.record("context", start)
            if "ledger/0" not in job.sources:
                raise RuntimeError("Missing expected source")
            start = perf_counter_ns()
            replies = await asyncio.gather(
                *(
                    host.handle(token, BrainRequest("parcel0", "team0", f"turn{i}"))
                    for i in range(2)
                )
            )
            trace.record("concurrent_pair", start)
            if any(r.status != Status.SUCCEEDED or "ledger/0" not in r.sources for r in replies):
                raise RuntimeError("Unverified concurrent result")
        tracemalloc.start()
        try:
            await memory.retrieve(user, request)
            peak = tracemalloc.get_traced_memory()[1]
        finally:
            tracemalloc.stop()
        await host.shutdown()
        return {
            "records": count,
            "pending": pending,
            "knowledge_peak_bytes": peak,
            "repeats": repeats,
            "mean_ms": {k: round(v / trace.calls[k] / 1e6, 3) for k, v in trace.ns.items()},
        }


async def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--sizes", type=int, nargs="+", default=[100, 1000, 10000])
    parser.add_argument("--repeats", type=int, default=3)
    parser.add_argument("--restart-only", action="store_true")
    parser.add_argument("--cycles", type=int, default=6)
    args = parser.parse_args()
    report = {
        "system": platform.system(),
        "python": platform.python_version(),
        "sqlite": sqlite3.sqlite_version,
        "restart": await restarts(args.cycles),
        "scale": [] if args.restart_only else [await scale(n, args.repeats) for n in args.sizes],
    }
    print(json.dumps(report, allow_nan=False))


if __name__ == "__main__":
    asyncio.run(main())
