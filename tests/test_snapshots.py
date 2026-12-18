"""Run migration, restore and scope checks against real local files."""

import sqlite3
import unittest
from contextlib import closing
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from time import time

from link_fixtures import directory_link

from violett.prime.access import TestSessions, provision
from violett.prime.actions import ActionGateway, Grant, Operation, Tool
from violett.prime.agenda import Goal
from violett.prime.brain import BrainDependencies, PrimeBrain
from violett.prime.investigations import Exploration
from violett.prime.knowledge import KnowledgeMemory
from violett.prime.memory import Note, VaultMemory
from violett.prime.procedures import ProcedureLibrary
from violett.prime.routing import MockProvider, ModelRouter
from violett.prime.snapshots import backup, restore
from violett.prime.types import BrainRequest, Status
from violett.prime.work import SQLiteWorkStore


class SnapshotTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self) -> None:
        self.base = Path(self.enterContext(TemporaryDirectory()))
        self.accounts = ("alpha", "beta")
        self.sessions = TestSessions(self.accounts)
        self.key = self.sessions.issue("alpha")
        self.user = self.sessions.authenticate(self.key)
        self.roots = provision(self.base / "live", self.sessions)
        self.store = SQLiteWorkStore(self.roots)
        self.library = ProcedureLibrary(self.roots, self.store)
        self.memory = KnowledgeMemory(self.roots)
        self.target = self.base / "backup"
        self.out = self.base / "restored"
        self.note = Note("box", "fact", "Locker blue", "review", project="test")
        self.writes = []

        async def effect(*args):
            self.writes.append(args)
            return "sent"

        tool = Tool("send", "test", {}, effect, lambda *_: True, operation=Operation.EXECUTE)
        self.deps = BrainDependencies(
            self.sessions,
            self.store,
            self.memory,
            ModelRouter((MockProvider(),)),
            ActionGateway([tool], {"alpha": [Grant("send")]}),
            exploration=Exploration(frozenset({"alpha"})),
        )

    def restore(self, digest: str) -> None:
        restore(self.target, self.out, expected_digest=digest, accounts=self.accounts)

    async def test_reopen_coordinated_snapshot_blocks_stale_authority(self) -> None:
        await self.memory.propose(self.user, self.note)
        await self.memory.approve(self.user, self.note.id)
        for uid, root in self.roots.items():
            (root / "vault" / "Prime" / "key.md").write_text(
                f"---\nid: key\ntype: fact\nsource: user\n---\n{uid} key"
            )
        brain = PrimeBrain(self.deps)
        done = await brain.handle(self.key, BrainRequest("hello"))
        waiting = await brain.handle(self.key, BrainRequest("/tool send {}"))
        approval = brain.inspect(self.key, waiting.task_id).approval_id
        self.assertTrue(approval)
        api = brain.investigations
        task = api.propose(self.key, Goal(263, time() + 300))
        api.approve(self.key, task, 1)
        await brain.shutdown()
        digest = backup(self.roots, self.target)
        await self.memory.delete(self.user, self.note.id)
        self.restore(digest)
        roots = {uid: self.out / uid for uid in self.accounts}
        store = SQLiteWorkStore(roots)
        memory = KnowledgeMemory(roots)
        procedures = ProcedureLibrary(roots, store)
        host = PrimeBrain(replace(self.deps, store=store, memory=memory, procedures=procedures))
        self.assertEqual(host.inspect(self.key, done.task_id).status, Status.SUCCEEDED)
        self.assertEqual((await memory.inspect(self.user, "box")).note, self.note)
        self.assertFalse(host.inspect(self.key, waiting.task_id).approval_id)
        with self.assertRaises(ValueError):
            await host.resume(self.key, waiting.task_id, approval=approval)
        self.assertEqual(host.investigations.inspect(self.key, task).stop, "restored")
        self.assertFalse(host.investigations.agenda(self.key))
        self.assertEqual(host.board(self.sessions.issue("beta")), [])
        self.assertEqual(self.writes, [])
        for uid in roots:
            owner = self.sessions.authenticate(self.sessions.issue(uid))
            self.assertEqual(
                (await VaultMemory(roots).retrieve(owner, BrainRequest("key")))[0].text,
                f"{uid} key",
            )
        self.assertEqual(brain.inspect(self.key, waiting.task_id).approval_id, approval)
        with self.assertRaises(ValueError):
            self.restore(digest)

    def test_busy_tamper_and_owner_mismatch(self) -> None:
        with self.store.lease(self.user, "held"), self.assertRaises(BlockingIOError):
            backup(self.roots, self.target)
        self.assertFalse(self.target.exists())
        digest = backup(self.roots, self.target)
        with self.assertRaises(ValueError):
            restore(self.target, self.out, expected_digest=digest, accounts=("alpha", "new"))
        with self.assertRaises(ValueError):
            self.restore("f" * 64)
        (self.target / "accounts" / "beta" / "vault" / "extra").write_bytes(b"late")
        with self.assertRaises(ValueError):
            self.restore(digest)
        self.assertFalse(self.out.exists())

    def test_empty_directories_are_part_of_the_manifest(self) -> None:
        digest = backup(self.roots, self.target)
        (self.target / "accounts" / "beta" / "vault" / "Prime").rmdir()
        with self.assertRaises(ValueError):
            self.restore(digest)
        self.assertFalse(self.out.exists())

    def test_reject_linked_or_unknown_data(self) -> None:
        link = self.roots["alpha"] / "vault" / "foreign"
        with directory_link(link, self.roots["beta"] / "vault"), self.assertRaises(ValueError):
            backup(self.roots, self.target)
        self.assertFalse(self.target.exists())
        for name, op in (
            ("prime", lambda: SQLiteWorkStore(self.roots)),
            ("knowledge", lambda: KnowledgeMemory(self.roots)),
            ("procedures", lambda: ProcedureLibrary(self.roots, self.store)),
        ):
            path = self.roots["alpha"] / "db" / (name + ".sqlite3")
            with closing(sqlite3.connect(path)) as db, db:
                db.execute("PRAGMA user_version=999")
            with self.assertRaises(ValueError):
                op()

    def test_snapshot_destinations_and_sources_must_be_real_directories(self) -> None:
        redirect = self.base / "alias"
        outside = self.base / "outside"
        outside.mkdir()
        with directory_link(redirect, outside), self.assertRaises(ValueError):
            backup(self.roots, redirect / "backup")
        self.assertFalse(list(outside.iterdir()))
        digest = backup(self.roots, self.target)
        with directory_link(redirect, self.target), self.assertRaises(ValueError):
            restore(redirect, self.out, expected_digest=digest, accounts=self.accounts)
        with directory_link(redirect, outside), self.assertRaises(ValueError):
            restore(self.target, redirect / "new", expected_digest=digest, accounts=self.accounts)
        self.assertFalse(list(outside.iterdir()))
        self.assertFalse(self.out.exists())

    def test_restore_rejects_redirect_even_when_contents_match_manifest(self) -> None:
        digest = backup(self.roots, self.target)
        prime = self.target / "accounts/alpha/vault/Prime"
        prime.rmdir()
        with (
            directory_link(prime, self.roots["alpha"] / "vault/Prime"),
            self.assertRaises(ValueError),
        ):
            self.restore(digest)
        self.assertFalse(self.out.exists())

    async def test_version_zero_upgrade_keeps_receipts_and_rejects_foreign_data(self) -> None:
        job = await PrimeBrain(self.deps).handle(self.key, BrainRequest("hello"))
        before = self.store.events(self.user, job.task_id)
        path = self.roots["alpha"] / "db" / "prime.sqlite3"
        with closing(sqlite3.connect(path)) as db, db:
            db.execute("DROP TABLE store_identity")
            db.execute("PRAGMA user_version=0")
        with self.assertRaises(ValueError):
            SQLiteWorkStore({"foreign": self.roots["alpha"]})
        upgraded = SQLiteWorkStore(self.roots)
        self.assertEqual(upgraded.events(self.user, job.task_id), before)
        self.assertEqual(upgraded.get(self.user, job.task_id).response(), job)
        with closing(sqlite3.connect(path)) as db:
            self.assertEqual(db.execute("PRAGMA user_version").fetchone(), (1,))

    async def test_management_methods_do_not_bypass_project_scope(self) -> None:
        scoped = replace(self.user, project="different")
        note = await self.memory.propose(self.user, self.note)
        for op in (self.memory.inspect, self.memory.approve, self.memory.delete):
            with self.assertRaises(LookupError):
                await op(scoped, note)
        with self.assertRaises(PermissionError):
            await self.memory.propose(scoped, replace(self.note, id="forged"))
        with self.assertRaises(PermissionError):
            await self.library.revision(scoped, BrainRequest("hello", "test"))
        self.assertIsNone((await self.memory.inspect(self.user, note)).approved)
