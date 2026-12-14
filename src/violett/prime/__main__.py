"""Offline demo host and terminal client with two synthetic test sessions."""

import argparse
import asyncio
from pathlib import Path
from tempfile import TemporaryDirectory

from .access import TestSessions, provision
from .actions import demo_gateway
from .brain import BrainDependencies, PrimeBrain
from .display import display
from .genesis import Forge, TestQueue
from .memory import VaultMemory
from .routing import MockProvider, ModelRouter
from .types import BrainRequest, EventKind, Status
from .work import Event, SQLiteWorkStore


async def demo(base: Path, question: str | None) -> None:
    accounts = ("fixture-a", "fixture-b")
    sessions = TestSessions(accounts)
    roots = provision(base, sessions)
    for account, color in zip(accounts, ("green", "blue")):
        path = roots[account] / "vault/Prime/Projects"
        path.mkdir(mode=0o700, exist_ok=True)
        if path.is_symlink():
            raise ValueError("Invalid fixture directory")
        try:
            with (path / "atlas.md").open("x", encoding="utf-8") as note:
                note.write(
                    "---\nid: atlas\ntype: project\nproject: atlas\nsource: user\n"
                    f"sensitivity: P1\n---\n# Atlas\nThe launch color is {color}.\n"
                )
        except FileExistsError:
            pass

    brain = PrimeBrain(
        BrainDependencies(
            sessions,
            SQLiteWorkStore(roots),
            VaultMemory(roots),
            ModelRouter((MockProvider(),)),
            demo_gateway(accounts),
            forge=Forge(TestQueue(), {(uid, "atlas"): () for uid in accounts}),
        )
    )
    for account in accounts:
        token = sessions.issue(account)
        previous = brain.board(token)
        for job in previous:
            if job.status is Status.DELEGATED:
                job.status = Status.BLOCKED
                job.reply = "The in-memory demo queue ended before delivery."
                brain.deps.store.save(job, Event(job.id, "demo_queue_closed", {}))
        print(f"{account} · {len(previous)} prior jobs")
        prompts = [question] if question else ["What is the launch color?", "add 7 and 5"]
        for text in prompts:
            print(f"> {text}")
            streamed = False
            async for event in brain.stream(token, BrainRequest(text, project="atlas")):
                if event.kind == EventKind.DELTA:
                    print(event.text, end="", flush=True)
                    streamed = True
                if event.response:
                    answer = display(event.response)
                    print("" if streamed else answer.text)
                    print(f"[{event.response.status}]", *answer.sources)
        sessions.revoke(token)


def main() -> None:
    parser = argparse.ArgumentParser(description="Local PRIME test host with deterministic replies")
    parser.add_argument("--ask", help="Run the same synthetic request for both test accounts")
    parser.add_argument("--persist", action="store_true", help="Retain synthetic state outside Git")
    args = parser.parse_args()
    if args.persist:
        asyncio.run(demo(Path.home() / ".violett-prime-demo", args.ask))
    else:
        with TemporaryDirectory() as directory:
            asyncio.run(demo(Path(directory), args.ask))


if __name__ == "__main__":
    main()
