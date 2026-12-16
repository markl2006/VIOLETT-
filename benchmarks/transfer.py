"""Synthetic reference lookup transfer. No private corpora, external services or model weights."""

import argparse
import asyncio
import json
import re
from collections.abc import AsyncGenerator
from dataclasses import asdict, dataclass, replace
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter

from violett.prime.access import TestSessions, provision
from violett.prime.brain import BrainDependencies, PrimeBrain
from violett.prime.builtins import project_gateway
from violett.prime.memory import Note
from violett.prime.procedures import Procedure, ProcedureLibrary, Trial
from violett.prime.routing import Inference, ModelRouter
from violett.prime.types import (
    BrainRequest,
    BrainResponse,
    Budget,
    Finish,
    Status,
    ToolCall,
    UserContext,
)
from violett.prime.work import SQLiteWorkStore, WorkStore

ACCOUNTS = ("alpha", "beta")
PROJECT = "catalog"
_KINDS = ("Find", "Retrieve", "Look up", "What is")


def case(n: int, uid: str = "alpha") -> Trial:
    key = f"ITEM{n:03}"
    reference = "REF-" + sha256(f"{uid}/{n}".encode()).hexdigest()[:10].upper()
    request = BrainRequest(
        f"{_KINDS[n % 4]} the reference for {key} in project notes?", PROJECT, key
    )
    return Trial(request, f"{reference} [Prime/{key}.md]")


class Catalog:
    """A deterministic synthetic store with short, medium and long records per owner."""

    def __init__(self) -> None:
        self.records: dict[tuple[str, str], Note] = {}

    def add(self, n: int, uid: str = "alpha") -> None:
        key = f"ITEM{n:03}"
        value, source = case(n, uid).expected.split()
        # Medium references fit the context card but not the search preview.
        body = "Shipment entry. " * (3, 22, 52)[n % 3]
        self.records[uid, key] = Note(
            "doc" + key, "fact", f"Record {key}\n{body}\nReference {value}", source[1:-1], PROJECT
        )

    async def retrieve(self, user: UserContext, request: BrainRequest) -> tuple[Note, ...]:
        if request.project != PROJECT:
            return ()
        key = request.text.upper().removeprefix("DOC")
        note = self.records.get((user.uid, key))
        return (note,) if note else ()


class Cards:
    def __init__(self, catalog: Catalog, enabled: bool, hint: Note | None) -> None:
        self.catalog, self.enabled, self.hint = catalog, enabled, hint

    async def retrieve(self, user: UserContext, request: BrainRequest) -> tuple[Note, ...]:
        cards: tuple[Note, ...] = (self.hint,) if self.hint else ()
        match = re.search(r"ITEM\d+", request.text)
        if self.enabled and match and request.project == PROJECT:
            record = self.catalog.records.get((user.uid, match[0]))
            if record:
                cards += (replace(record, text=record.text[:512]),)
        return cards


class Reader:
    """A shallow scripted reader can follow a retrieved two-step method."""

    name = "reference-fixture"
    cloud = False
    low_latency = True
    supports_tools = True
    reserve_micros = 0

    def __init__(self, teacher: bool = False, defect: bool = False) -> None:
        self.teacher, self.defect = teacher, defect

    def respond(self, prompt: Inference) -> str | ToolCall:
        last = prompt.messages[-1]
        records = [json.loads(line) for line in prompt.context.splitlines()]
        method = self.teacher or any(
            r.get("kind") == "procedure" and "search_notes then read_note" in r["text"]
            for r in records
        )
        if last.tool_name == "read_note":
            record = json.loads(last.content)
        elif last.tool_name == "search_notes":
            notes = json.loads(last.content)["notes"]
            if len(notes) != 1:
                return "Which record?"
            record = notes[0]
            if method:
                return ToolCall("read_note", {"note_id": record["id"]})
        else:
            cards = [r for r in records if r.get("kind") == "fact"]
            if method or not cards:
                key = re.findall(r"ITEM\d+", prompt.text)[0]
                return ToolCall("search_notes", {"query": key})
            record = cards[0]
        matches = re.findall(r"^Reference (\S+)$", record["text"], re.MULTILINE)
        if len(matches) != 1 or self.defect:
            return "No complete reference."
        return f"{matches[0]} [{record['source']}]"

    async def stream(
        self, prompt: Inference, budget: Budget
    ) -> AsyncGenerator[ToolCall | str | Finish, None]:
        yield self.respond(prompt)
        yield Finish("stop")


class Fixture:
    def __init__(self, base: Path) -> None:
        self.base = base
        self.sessions = TestSessions(ACCOUNTS)
        self.roots = provision(base / "production-fixture", self.sessions)
        self.store = SQLiteWorkStore(self.roots)
        self.token = self.sessions.issue("alpha")
        self.user = self.sessions.authenticate(self.token)
        self.catalog = Catalog()
        self.library = ProcedureLibrary(self.roots, self.store, memory=self.catalog)
        self.trials = 0

    def host(
        self,
        *,
        store: WorkStore | None = None,
        cards: bool = True,
        hint: Note | None = None,
        library: bool = False,
        teacher: bool = False,
        defect: bool = False,
    ) -> PrimeBrain:
        store = store or self.store
        return PrimeBrain(
            BrainDependencies(
                self.sessions,
                store,
                Cards(self.catalog, cards, hint),
                ModelRouter([Reader(teacher, defect)]),
                project_gateway(ACCOUNTS, self.catalog, store),
                procedures=self.library if library else None,
                research=True,
            )
        )

    async def propose(self) -> Procedure:
        host = self.host(teacher=True)
        ids = []
        for n in range(3):
            self.catalog.add(n)
            ids.append((await host.handle(self.token, case(n).request)).task_id)
        await host.shutdown()
        shallow = self.host(cards=False)
        for n in (5, 8):
            self.catalog.add(n)
            ids.append((await shallow.handle(self.token, case(n).request)).task_id)
        await shallow.shutdown()
        return await self.library.propose(self.user, tuple(ids))

    async def trial(
        self, request: BrainRequest, hint: Note | None, defect: bool = False
    ) -> tuple[BrainResponse, WorkStore]:
        self.trials += 1
        store = SQLiteWorkStore(provision(self.base / f"arm-{self.trials}", self.sessions))
        host = self.host(store=store, hint=hint, defect=defect)
        try:
            return await host.handle(self.token, request), store
        finally:
            await host.shutdown()

    def validation(self) -> tuple[Trial, ...]:
        for n in range(10, 16):
            self.catalog.add(n)
        return tuple(case(n) for n in range(10, 16))

    async def review(self) -> Procedure:
        candidate = await self.propose()
        report = await self.library.evaluate(
            self.user, candidate.source, self.validation(), self.trial
        )
        if not report.passed:
            raise RuntimeError("Reference validation failed")
        # Explicit test-owner approval in an isolated, disposable fixture only.
        return await self.library.approve(self.user, candidate.source)


@dataclass
class Scores:
    solved: int = 0
    input_units: int = 0
    output_units: int = 0
    rounds: int = 0
    tools: int = 0
    elapsed_ms: float = 0.0


async def benchmark(items: int = 100) -> dict[str, object]:
    if not 3 <= items <= 300:
        raise ValueError("Choose 3–300 synthetic transfers")
    with TemporaryDirectory() as folder:
        scores = {}
        correct: dict[str, set[int]] = {}
        for arm in ("no_background", "memory", "approved"):
            fixture = Fixture(Path(folder) / arm)
            if arm == "approved":
                await fixture.review()
            host = fixture.host(cards=arm != "no_background", library=arm == "approved")
            score = Scores()
            correct[arm] = set()
            for n in range(100, 100 + items):
                fixture.catalog.add(n)
                task = case(n)
                start = perf_counter()
                result = await host.handle(fixture.token, task.request)
                score.elapsed_ms += (perf_counter() - start) * 1000
                job = host.inspect(fixture.token, result.task_id)
                matches = (
                    result.status == Status.SUCCEEDED
                    and result.text == task.expected
                    and f"Prime/ITEM{n:03}.md" in result.sources
                )
                if arm == "approved":
                    matches = (
                        matches
                        and bool(job.cognition and job.cognition.procedure)
                        and (
                            [s.call.name for s in job.dialogue.steps if s.result]
                            == ["search_notes", "read_note"]
                        )
                    )
                if matches:
                    score.solved += 1
                    correct[arm].add(n)
                score.input_units += job.metrics.input_tokens
                score.output_units += job.metrics.output_tokens
                score.rounds += job.metrics.model_rounds
                score.tools += job.metrics.tool_rounds
            score.elapsed_ms = round(score.elapsed_ms, 2)
            scores[arm] = asdict(score)
            await host.shutdown()
        return {
            "provider": Reader.name,
            "held_out_per_arm": items,
            "scores": scores,
            "regressions": len(
                (correct["memory"] | correct["no_background"]) - correct["approved"]
            ),
        }


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--items", type=int, default=100)
    print(json.dumps(asyncio.run(benchmark(parser.parse_args().items)), indent=2))
