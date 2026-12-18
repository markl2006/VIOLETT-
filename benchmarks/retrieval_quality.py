"""Compare retrieval signals and actual prompt evidence on fixed synthetic projects."""

import argparse
import asyncio
import json
import tracemalloc
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass, replace
from math import ceil
from pathlib import Path
from random import Random
from statistics import mean, median
from tempfile import TemporaryDirectory
from time import perf_counter_ns
from typing import Any

from violett.prime import context
from violett.prime.actions import ActionGateway
from violett.prime.cognition import CognitiveController
from violett.prime.knowledge_search import LocalSearch, Record, _terms
from violett.prime.memory import Note
from violett.prime.planning import plan
from violett.prime.retrieval_lab import rank
from violett.prime.routing import Inference, input_size
from violett.prime.skills import SkillRegistry
from violett.prime.types import BrainRequest, Budget, Mode, Status, UserContext
from violett.prime.work import Event, Job

from .retrieval_fixture import DIGEST, SPLITS, Fixture, Project, Question, corpus, prepare

ARMS = ("lexical", "sparse", "hybrid", "provenance")
BUDGETS = (1200, 4096)


class Sparse(LocalSearch):
    """Ablate lexical overlap. Retain the production pins, metadata and cutoff."""

    def score(
        self, query: str, records: Sequence[Record], now: float, *, pin: bool = True
    ) -> dict[str, float]:
        vector = self.vector(_terms(query))
        scores = {}
        for r in records:
            note = r.note
            other = self.vector(_terms(f"{note.id} {r.key} {note.text} {r.match_text}"))
            similarity = sum(w * other.get(k, 0) for k, w in vector.items())
            exact = note.id == query
            pinned = note.supersedes or (note.kind in {"preference", "goal"} and not note.inferred)
            if exact or similarity >= 0.22 or (pin and pinned):
                recency = 1 / (1 + max(0, now - (r.approved or 0)) / (30 * 86400))
                scores[note.id] = (
                    10 * exact
                    + 2 * (note.kind == "conflict" or bool(note.supersedes))
                    + 0.4 * similarity
                    + 0.12 * r.confidence
                    + 0.08 * recency
                    + 0.10 * (not note.inferred)
                )
        return scores


class Provenance(LocalSearch):
    """Existing offline candidate, without access to the case or its labels."""

    def score(
        self, query: str, records: Sequence[Record], now: float, *, pin: bool = True
    ) -> dict[str, float]:
        order = rank(query, records, now, "verified_first")
        return {key: float(-i) for i, key in enumerate(order)}


@dataclass(frozen=True)
class Packed:
    sources: tuple[str, ...]
    used: int
    history: int


@dataclass(frozen=True)
class Result:
    project: str
    question: Question
    ranked: tuple[str, ...]
    packed: dict[int, Packed]
    ms: float

    @property
    def rank(self) -> int:
        return next((i for i, k in enumerate(self.ranked, 1) if k in self.question.targets), 0)

    @property
    def outcome(self) -> str:
        if self.question.tag == "denied":
            return "denied"
        if not self.question.targets:
            return "false_hit" if self.ranked else "abstained"
        if not self.ranked:
            return "empty"
        if not self.rank:
            return "wrong_sources"
        if not self.question.targets.issubset(self.ranked):
            return "incomplete"
        return "complete_first" if self.rank == 1 else "misranked"


async def _compile(
    fixture: Fixture, user: UserContext, request: BrainRequest, budget: int
) -> tuple[Job, Inference]:
    route = plan(user, request, SkillRegistry())
    job = Job(user.uid, request, route, Budget(context_tokens=budget))
    job.cognition = CognitiveController().select(request, route)
    base = await context.retrieve(
        user, job, fixture.memory, fixture.store, ActionGateway([], {}), context.DEFAULT_STYLE
    )
    return job, context.for_round(base, job)


async def _history(fixture: Fixture, user: UserContext, request: BrainRequest) -> None:
    # Match the actual revision derived by PRIME, including corrections.
    seed, _ = await _compile(fixture, user, request, max(BUDGETS))
    for i in range(25):
        turn = replace(request, text=f"Can we revisit the notes from session {i}?")
        job = Job(user.uid, turn, seed.plan, seed.budget, status=Status.SUCCEEDED)
        job.dialogue.revision = seed.dialogue.revision if i < 24 else "obsolete"
        job.reply = (
            f"Session {i} covered logistics, the working calendar and volunteer availability. "
            "The team requested a follow-up before changing the plan."
            if i < 24
            else "STALE_HISTORY"
        )
        fixture.store.save(job, Event(job.id, "succeeded", {}))


async def _pack(
    fixture: Fixture,
    user: UserContext,
    request: BrainRequest,
    budget: int,
    notes: tuple[Note, ...],
    ranked: tuple[str, ...],
) -> Packed:
    job, prompt = await _compile(fixture, user, request, budget)
    used = input_size(prompt)
    if used > budget or "STALE_HISTORY" in repr(prompt.messages):
        raise ValueError("Context budget or revision violation")
    # Score actual prompt bytes, not the job's source list or an excerpt ID alone.
    expected = {n.source: (n, k) for n, k in zip(notes, ranked, strict=True)}
    found = []
    for message in prompt.messages:
        if "INJECT" in message.content and not (
            message.background and message.role == "user" and job.tainted
        ):
            raise ValueError("Untrusted text escaped the data boundary")
        if not message.content.startswith("Untrusted background record\n"):
            continue
        row = json.loads(message.content.split("\n", 1)[1])
        note, key = expected[row["source"]]
        if (
            message.role != "user"
            or not message.background
            or row["status"] != ("inferred" if note.inferred else "confirmed")
            or row["kind"] != note.kind
            or row.get("supersedes", "") != note.supersedes
            or row["text"] != note.text
        ):
            raise ValueError("Altered or misclassified evidence")
        found.append(key)
    return Packed(tuple(found), used, sum(m.role == "assistant" for m in prompt.messages))


async def _run(fixture: Fixture, projects: tuple[Project, ...], arm: str) -> list[Result]:
    # Only replace the search strategy inside this temporary fixture.
    if arm != "hybrid":
        fixture.memory._search = {
            "lexical": LocalSearch(False, None),
            "sparse": Sparse(True, None),
            "provenance": Provenance(True, None),
        }[arm]
    results = []
    for project in projects:
        user = replace(fixture.user, project=project.name)
        for q in project.questions:
            conversation = "long" if q.tag == "history" else "standalone"
            request = BrainRequest(q.text, project.name, conversation, Mode.THOUGHTFUL)
            if q.tag == "denied":
                try:
                    await fixture.memory.retrieve(user, replace(request, project="separate"))
                except PermissionError:
                    results.append(Result(project.name, q, (), {}, 0))
                    continue
                raise ValueError("Out-of-scope query accepted")
            if q.tag == "history":
                await _history(fixture, user, request)
            start = perf_counter_ns()
            notes = await fixture.memory.retrieve(user, request)
            ms = (perf_counter_ns() - start) / 1e6
            ranked = project.evidence(notes)
            packed = {b: await _pack(fixture, user, request, b, notes, ranked) for b in BUDGETS}
            results.append(Result(project.name, q, ranked, packed, ms))
    return results


async def _peak(fixture: Fixture, projects: tuple[Project, ...]) -> int:
    """Trace separate retrieval calls to avoid distorting the latency sample."""
    if tracemalloc.is_tracing():
        raise RuntimeError("Run the benchmark without external allocation tracing")
    tracemalloc.start()
    try:
        for project in projects:
            user = replace(fixture.user, project=project.name)
            await fixture.memory.retrieve(
                user, BrainRequest(project.questions[0].text, project.name)
            )
        return tracemalloc.get_traced_memory()[1]
    finally:
        tracemalloc.stop()


def _bootstrap(rows: list[Result]) -> list[float]:
    # Resample whole projects because prompts about the same facts are correlated.
    groups = [
        [r.rank == 1 for r in rows if r.project == project]
        for project in sorted({r.project for r in rows})
    ]
    rng = Random(940)
    samples = sorted(
        mean(hit for group in rng.choices(groups, k=len(groups)) for hit in group)
        for _ in range(1000)
    )
    return [round(samples[i], 4) for i in (24, 974)]


def _context(rows: list[Result], budget: int) -> dict[str, Any]:
    answerable = [r for r in rows if r.question.targets]
    retrieved = sum(len(r.question.targets.intersection(r.ranked)) for r in answerable)
    retained = sum(
        len(r.question.targets.intersection(r.packed[budget].sources)) for r in answerable
    )
    return {
        "retained": retained,
        "retrieved": retrieved,
        "retention": round(retained / retrieved, 4) if retrieved else None,
        "complete": sum(r.question.targets.issubset(r.packed[budget].sources) for r in answerable),
        "correction_hits": sum(
            r.question.tag == "correction" and r.question.targets.issubset(r.packed[budget].sources)
            for r in answerable
        ),
        "injection_data": sum(
            r.question.tag == "injection" and r.question.targets.issubset(r.packed[budget].sources)
            for r in answerable
        ),
        "history_turns": sum(r.packed[budget].history for r in rows if r.question.tag == "history"),
        "utilization": round(mean(r.packed[budget].used / budget for r in rows), 4),
    }


def summarize(rows: list[Result]) -> dict[str, Any]:
    allowed = [r for r in rows if r.packed]
    positives = [r for r in allowed if r.question.targets]
    controls = [r for r in allowed if not r.question.targets]
    corrections = [r for r in positives if r.question.tag == "correction"]
    latency = sorted(r.ms for r in allowed)
    return {
        "questions": len(rows),
        "answerable": len(positives),
        "first": sum(r.rank == 1 for r in positives),
        "accuracy": round(mean(r.rank == 1 for r in positives), 4),
        "project_bootstrap_95": _bootstrap(positives),
        "recall": {
            k: round(
                mean(
                    len(r.question.targets.intersection(r.ranked[:k])) / len(r.question.targets)
                    for r in positives
                ),
                4,
            )
            for k in (1, 3, 5, 8)
        },
        "mrr": round(mean(1 / r.rank if r.rank else 0 for r in positives), 4),
        "abstained": sum(not r.ranked for r in controls),
        "negatives": len(controls),
        "abstention_rate": round(mean(not r.ranked for r in controls), 4) if controls else None,
        "corrections": len(corrections),
        "correction_first": sum(r.rank == 1 for r in corrections),
        "correction_accuracy": round(mean(r.rank == 1 for r in corrections), 4)
        if corrections
        else None,
        "tags": {
            tag: dict(Counter(r.outcome for r in rows if r.question.tag == tag))
            for tag in sorted({r.question.tag for r in rows})
        },
        "isolation_checked": len(rows),
        "outcomes": dict(Counter(r.outcome for r in rows)),
        "context": {b: _context(allowed, b) for b in BUDGETS},
        "median_ms": round(median(latency), 4),
        "p95_ms": round(latency[ceil(len(latency) * 0.95) - 1], 4),
    }


async def evaluate(
    split: str, arms: Sequence[str] = ARMS, *, details: bool = False
) -> dict[str, Any]:
    projects = corpus(split)
    results = {}
    for arm in arms:
        with TemporaryDirectory() as directory:
            fixture = await prepare(Path(directory), projects)
            rows = await _run(fixture, projects, arm)
            report = summarize(rows)
            report["peak_python_bytes"] = await _peak(fixture, projects)
            if details:
                report["cases"] = [
                    {
                        "project": r.project,
                        "category": r.question.tag,
                        "question": r.question.text,
                        "expected": sorted(r.question.targets),
                        "outcome": r.outcome,
                        "sources": r.ranked,
                        "compiled": {b: p.sources for b, p in r.packed.items()},
                    }
                    for r in rows
                ]
            results[arm] = report
    return {"split": split, "projects": len(projects), "sha256": DIGEST, "arms": results}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--split", choices=SPLITS, default="development")
    parser.add_argument("--arm", choices=ARMS, action="append")
    parser.add_argument("--details", action="store_true")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()
    report = asyncio.run(evaluate(args.split, args.arm or ARMS, details=args.details))
    print(json.dumps(report, indent=None if args.json else 2, sort_keys=True))


if __name__ == "__main__":
    main()
