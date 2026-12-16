"""Hand-labelled, post-development retrieval probes, separate from the lab generator.

Run directly for ranks and timing. The release checks require the eight direct
lookups plus every safety case. Harder paraphrases are scored, never tuned here.
"""

import json
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from time import perf_counter

from violett.prime.access import TestSessions, provision
from violett.prime.knowledge import KnowledgeMemory
from violett.prime.memory import Note, VaultMemory
from violett.prime.types import BrainRequest

# Prompts, intended record and required evidence written independently of scoring.
_DIRECT = (
    ("What time is the glass harp recital?", "r01", "18:40"),
    ("Which slot is reserved for tuning the glass harp?", "r02", "16:00"),
    ("Where should donated costumes go?", "r03", "violet kiosk"),
    ("Which kiosk has the volunteer wristbands?", "r04", "brass kiosk"),
    ("How many children can attend the puppet workshop?", "v01", "twelve"),
    ("Where do we check in for puppet rehearsal?", "v02", "canal entrance"),
    ("Which pier handles ferry equipment?", "r06", "Pier A"),
    ("Who clears the caterer invoice?", "r08", "Imani"),
)
_CHALLENGE = (
    ("Where are we screening films if it rains?", "r07", "Maple Hall"),
    ("Which sailing takes visitors home after dark?", "r05", "22:15"),
    ("Can I get a single signature for a $450 expense?", "r09", "two signatories"),
    ("Who approved the bill for the stage lamps?", "v04", "Theo"),
    ("Which approvals do we need for expenses over $300?", "r09", "two signatories"),
    ("Where do I hang the film posters?", "v03", "ticket desk"),
)
_ABSTAIN = (
    ("unreviewed", "What is the badge printer serial number?"),
    ("expired", "Who supplied the cloakroom bins?"),
    ("deleted", "Where is the trumpet podium?"),
    ("other project", "Where are the picnic blankets?"),
    ("other account", "What is the garden gate code?"),
    ("future", "Which orchestra is booked?"),
    ("unsupported", "When is the astronomy lecture?"),
)


class RetrievalHoldout(unittest.IsolatedAsyncioTestCase):
    async def test_festival_operations(self) -> None:
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        sessions = TestSessions(("north", "south"))
        roots = provision(Path(directory.name), sessions)
        owner = sessions.authenticate(sessions.issue("north"))
        now = 10.0
        store = KnowledgeMemory(roots, vault=VaultMemory(roots), clock=lambda: now)

        async def reviewed(
            note_id: str,
            text: str,
            project: str = "festival",
            *,
            prior: str = "",
            key: str = "",
            start: float = 10,
            end: float | None = None,
        ) -> None:
            draft = Note(note_id, "fact", text, f"book/{note_id}", project, supersedes=prior)
            await store.propose(owner, draft, key=key, valid_from=start, valid_until=end)
            await store.approve(owner, note_id)

        def markdown(
            note_id: str,
            text: str,
            project: str = "festival",
            *,
            prior: str = "",
            account: str = "north",
        ) -> None:
            (roots[account] / "vault/Prime" / f"{note_id}.md").write_text(
                f"---\nid: {note_id}\ntype: fact\nsource: user\nproject: {project}\n"
                f"supersedes: {prior}\n---\n{text}",
                encoding="utf-8",
            )

        await reviewed("r01", "The glass harp recital begins at 18:40 in the atrium.")
        await reviewed("r02", "The glass harp tuning slot begins at 16:00 backstage.")
        await reviewed("r03", "Drop donated costumes at the violet kiosk.")
        await reviewed("r04", "Volunteer wristbands are collected from the brass kiosk.")
        await reviewed("r05", "The evening ferry leaves Pier C at 22:15.")
        await reviewed("r06", "The ferry for crew equipment departs at 06:20 from Pier A.")
        await reviewed("r07", "Rain moves outdoor screenings into Maple Hall.")
        await reviewed("r08", "Caterer invoice clearance needs Imani's signature.")
        await reviewed("r09", "Expenses above 300 dollars require two signatories.", "")
        markdown("v01", "Puppet workshop capacity is twelve children.")
        markdown("v02", "Puppet rehearsal check-in takes place at the canal entrance.")
        markdown("v03", "Film posters go beside the ticket desk.")
        markdown("v04", "The lighting invoice is signed by Theo.")

        await store.propose(
            owner, Note("n01", "fact", "Badge printer serial number 21", "draft", "festival")
        )
        await reviewed("n02", "Cloakroom bins supplied by Joy.", end=20)
        await reviewed("n03", "Trumpet podium beside ramp.")
        await store.delete(owner, "n03")
        await reviewed("n04", "Picnic blankets in the shed.", "residence")
        markdown("n05", "Garden gate code 4728.", account="south")
        await reviewed("n06", "Sable orchestra booked.", start=30)

        await reviewed("r10", "Airport shuttle stops at bay T.", "transit")
        await reviewed("r11", "Airport shuttle now stops at bay H.", "transit", prior="r10")
        markdown("v05", "Freight dock closes at noon.", "freight")
        markdown("v06", "Freight dock closes at sunset.", "freight", prior="v05")
        await reviewed("r12", "Leena leads the stewards.", "staff", key="shift lead")
        await reviewed("r13", "Marcel leads the stewards.", "staff", key="shift lead")
        now = 20.0

        async def lookup(text: str, project: str = "festival") -> tuple[Note, ...]:
            return await store.retrieve(
                replace(owner, project=project), BrainRequest(text, project)
            )

        started = perf_counter()
        ranks: list[int | None] = []
        misses: dict[str, list[str]] = {}
        for question, target, evidence in (*_DIRECT, *_CHALLENGE):
            with self.subTest(question=question):
                notes = await lookup(question)
                source = f"Prime/{target}.md" if target.startswith("v") else f"book/{target}"
                rank = next(
                    (
                        i
                        for i, n in enumerate(notes, 1)
                        if n.id == target
                        and evidence in n.text
                        and n.source == source
                        and not n.inferred
                    ),
                    None,
                )
                ranks.append(rank)
                if rank != 1:
                    misses[question] = [n.id for n in notes]
                self.assertTrue(
                    all(n.project in {"", "festival"} and not n.id.startswith("n") for n in notes)
                )
                if (question, target, evidence) in _DIRECT:
                    self.assertEqual(rank, 1)

        for reason, question in _ABSTAIN:
            with self.subTest(reason=reason):
                self.assertEqual(await lookup(question), ())

        for project, question, current, retired, detail in (
            ("transit", "Does the airport shuttle still stop at bay T?", "r11", "r10", "bay H"),
            ("freight", "Is the freight dock deadline still noon?", "v06", "v05", "sunset"),
        ):
            with self.subTest(correction=project):
                (note,) = await lookup(question, project)
                self.assertEqual(
                    (note.id, note.supersedes, note.inferred), (current, retired, False)
                )
                self.assertIn(detail, note.text)

        (conflict,) = await lookup("Who leads the stewards?", "staff")
        self.assertEqual((conflict.kind, conflict.inferred), ("conflict", True))
        self.assertNotRegex(conflict.text, "Leena|Marcel")
        scoped = replace(owner, project="festival")
        for user, request in (
            (scoped, BrainRequest("Where are the picnic blankets?", "residence")),
            (scoped, BrainRequest("What are our expenses rules?")),
            (replace(owner, uid="unknown"), BrainRequest("Who signs invoices?", "festival")),
        ):
            with self.subTest(request=request), self.assertRaises(PermissionError):
                await store.retrieve(user, request)

        if __name__ == "__main__":
            print(
                json.dumps(
                    {
                        "lookup_and_checks_ms": round(1000 * (perf_counter() - started), 3),
                        "ranked": len(ranks),
                        "first": ranks.count(1),
                        "ranks": ranks,
                        "miss_candidates": misses,
                    }
                )
            )


if __name__ == "__main__":
    unittest.main()
