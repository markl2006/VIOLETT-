"""The synthetic Forge worker gets no delivery privilege from a read-only contract."""

import unittest
from dataclasses import replace
from hashlib import sha256

from benchmarks.transfer_forge import _GOAL, _PROJECT, _authorize, demonstrate
from violett.prime.access import TestSessions
from violett.prime.genesis import Forge, TestQueue
from violett.prime.types import Budget


class ForgeTransferTests(unittest.IsolatedAsyncioTestCase):
    async def test_defect_is_repaired_approved_and_delivered_exactly_once(self) -> None:
        report = await demonstrate()
        expected = b'{"ELM": "B-09", "OAK": "C-84", "PINE": "A-17"}'
        self.assertEqual((report.status, report.checks), ("succeeded", ("missing OAK", "pass")))
        self.assertEqual(report.digest, sha256(expected).hexdigest())
        self.assertTrue(report.approval and report.resumed)
        self.assertEqual(report.writes, 1)

    async def test_missing_approval_and_failed_repair_both_stop_before_delivery(self) -> None:
        pending = await demonstrate(approve=False)
        self.assertEqual(pending.status, "awaiting_approval")
        rejected = await demonstrate(fail_repair=True)
        self.assertEqual(rejected.status, "repair_limit")
        self.assertEqual(rejected.checks, ("missing OAK", "missing PINE"))
        for report in (pending, rejected):
            self.assertFalse(report.approval or report.writes or report.digest)

    def test_forged_scope_expiry_and_cross_owner_access_fail_closed(self) -> None:
        sessions = TestSessions(("alpha", "beta"))
        user = replace(sessions.authenticate(sessions.issue("alpha")), project=_PROJECT)
        forge = Forge(TestQueue(), {(user.uid, _PROJECT): ("catalog.csv",)})
        contract = forge.contract(user, "id", _PROJECT, _GOAL, Budget())
        _authorize(contract, user)
        with self.assertRaises(PermissionError):
            _authorize(
                contract, replace(sessions.authenticate(sessions.issue("beta")), project=_PROJECT)
            )
        with self.assertRaises(PermissionError):
            _authorize(contract, replace(user, project="elsewhere"))
        for scope in (
            replace(contract.scope, expires=0),
            replace(contract.scope, resources=("another.csv",)),
            replace(contract.scope, operations=("read", "write")),
        ):
            with self.assertRaises(PermissionError):
                _authorize(replace(contract, scope=scope), user)
