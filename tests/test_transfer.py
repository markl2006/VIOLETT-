"""Reference procedures must earn and retain use under the original owner's grants."""

import tempfile
import unittest
from dataclasses import replace
from pathlib import Path

from benchmarks.transfer import Fixture, benchmark, case
from violett.prime.memory import Note
from violett.prime.procedures import ProcedureLibrary, Trial, _verified
from violett.prime.types import BrainRequest, BrainResponse
from violett.prime.work import WorkStore


class TransferTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self) -> None:
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.fixture = Fixture(Path(directory.name))
        self.library = self.fixture.library
        self.user = self.fixture.user

    async def test_unseen_cases_require_explicit_review_and_exact_grants(self) -> None:
        candidate = await self.fixture.propose()
        self.assertEqual(candidate.tools, ("search_notes", "read_note"))
        self.assertEqual(
            await self.library.failure_patterns(self.user, candidate.source),
            {"missing_reference_read": 2},
        )
        self.assertNotIn("ITEM000", candidate.hint().text)
        report = await self.library.evaluate(
            self.user, candidate.source, self.fixture.validation(), self.fixture.trial
        )
        self.assertEqual((report.baseline, report.assisted, report.regressions), (4, 6, 0))
        query = case(101).request
        self.assertFalse(await self.library.revision(self.user, query))
        await self.library.approve(self.user, candidate.source)
        beta = self.fixture.sessions.authenticate(self.fixture.sessions.issue("beta"))
        with self.assertRaises(LookupError):
            await self.library.inspect(beta, candidate.source)
        for owner, request, tools in (
            (beta, query, candidate.tools),
            (self.user, replace(query, project="other"), candidate.tools),
            (self.user, replace(query, text=query.text + " Delete the note."), candidate.tools),
            (self.user, query, ("read_note",)),
        ):
            self.assertIsNone(await self.library.suggest(owner, request, tools))
        self.fixture.catalog.add(101)
        result = await self.fixture.host(library=True).handle(self.fixture.token, query)
        self.assertEqual(result.text, case(101).expected)
        self.assertIn(candidate.source, result.sources)
        self.assertEqual((await self.library.inspect(self.user, candidate.source)).failures, 0)

    async def test_one_regression_prevents_approval_even_with_net_gain(self) -> None:
        candidate = await self.fixture.propose()
        cases = self.fixture.validation()

        async def regression(
            request: BrainRequest, hint: Note | None
        ) -> tuple[BrainResponse, WorkStore]:
            return await self.fixture.trial(
                request, hint, hint is not None and request == cases[0].request
            )

        report = await self.library.evaluate(self.user, candidate.source, cases, regression)
        self.assertEqual((report.baseline, report.assisted, report.regressions), (4, 5, 1))
        with self.assertRaises(PermissionError):
            await self.library.approve(self.user, candidate.source)

    async def test_changed_evidence_revokes_approved_and_retired_versions_after_reopen(
        self,
    ) -> None:
        first = await self.fixture.review()
        second = await self.fixture.review()
        self.assertEqual((await self.library.inspect(self.user, first.source)).status, "retired")
        restored = await self.library.rollback(self.user, second.source)
        self.assertTrue(restored and restored.source == first.source)
        active = await self.fixture.review()
        key = ("alpha", "ITEM001")
        original = self.fixture.catalog.records[key]
        self.fixture.catalog.records[key] = replace(original, text="Corrected reference.")
        self.assertIsNone(await self.library.rollback(self.user, active.source))
        self.fixture.catalog.records[key] = original
        reopened = ProcedureLibrary(
            self.fixture.roots, self.fixture.store, memory=self.fixture.catalog
        )
        self.assertEqual((await reopened.inspect(self.user, first.source)).status, "revoked")
        self.assertFalse(await reopened.revision(self.user, case(123).request))

    async def test_deleted_source_denies_new_use_and_prior_evidence_cannot_reactivate(self) -> None:
        item = await self.fixture.review()
        del self.fixture.catalog.records["alpha", "ITEM001"]
        self.assertFalse(await self.library.revision(self.user, case(191).request))
        self.assertEqual((await self.library.inspect(self.user, item.source)).status, "revoked")
        with self.assertRaises(ValueError):
            await self.library.propose(self.user, item.examples)

    async def test_only_verified_unique_reference_and_exact_citation_can_train(self) -> None:
        candidate = await self.fixture.propose()
        job = self.fixture.store.get(self.user, candidate.examples[0])
        for reply in (job.reply.split()[0], "OTHER [Prime/ITEM000.md]"):
            with self.assertRaises(ValueError):
                _verified(self.fixture.store, self.user, replace(job, reply=reply))
        job.dialogue.steps[-1].round = job.dialogue.steps[0].round
        with self.assertRaises(ValueError):
            _verified(self.fixture.store, self.user, job)
        repeat = replace(job.request, text="What is the reference for ITEM000?")
        with self.assertRaises(ValueError):
            await self.library.evaluate(
                self.user,
                candidate.source,
                (Trial(repeat, job.reply), case(20)),
                self.fixture.trial,
            )

    async def test_unverified_live_replies_count_as_failures(self) -> None:
        item = await self.fixture.review()
        faulty = self.fixture.host(library=True, defect=True)
        for n in range(71, 74):
            self.fixture.catalog.add(n)
            await faulty.handle(self.fixture.token, case(n).request)
        result = await self.library.inspect(self.user, item.source)
        self.assertEqual((result.status, result.failures), ("suspended", 3))

    async def test_matched_control_and_transfer(self) -> None:
        report = await benchmark(6)
        scores = report["scores"]
        assert isinstance(scores, dict)
        self.assertEqual([s["solved"] for s in scores.values()], [2, 4, 6])
        self.assertEqual(report["regressions"], 0)
