import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from violett.prime.access import TestSessions, provision
from violett.prime.planning import Plan, Route
from violett.prime.types import BrainRequest, Budget, Intent, Status
from violett.prime.work import Event, Job, SQLiteWorkStore


class TimelineTests(unittest.TestCase):
    def test_atomic_revision_and_permanent_tombstone(self) -> None:
        host = TestSessions(("alpha", "beta"))
        owner = host.authenticate(host.issue("alpha"))
        other = host.authenticate(host.issue("beta"))
        roots = provision(Path(self.enterContext(TemporaryDirectory())), host)
        store = SQLiteWorkStore(roots)
        req = BrainRequest("diagnose")
        job = Job(
            owner.uid,
            req,
            Plan(Intent.OBJECTIVE, Route.INVESTIGATION, "score"),
            Budget(),
            status=Status.CHECKPOINTED,
        )
        event = Event(job.id, "goal", {"v": 1})
        store.append_revision(job, event, 0)
        self.assertEqual(store.events(other, job.id), [])
        stale = store.get(owner, job.id)
        job.status = Status.SUCCEEDED
        store.append_revision(job, Event(job.id, "scored", {}), 1)
        self.assertEqual(store.recent(owner, req), ())
        with self.assertRaises(ValueError):
            store.append_revision(stale, event, 1)
        job.status = Status.CANCELLED
        store.append_revision(job, Event(job.id, "erased", {}), 2, erase=True)
        store = SQLiteWorkStore(roots)
        with self.assertRaises(ValueError):
            store.append_revision(stale, event, 1)
        with self.assertRaises(ValueError):
            store.save(stale, event)
        stale.plan = Plan(Intent.OBJECTIVE, Route.ANSWER, "answer")
        with self.assertRaises(ValueError):
            store.save(stale, event)
        with self.assertRaises(ValueError):
            store.save(stale, Event("other", "queued", {}))
        self.assertEqual([e.name for e in store.events(owner, job.id)], ["erased"])
