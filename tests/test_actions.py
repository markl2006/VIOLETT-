import asyncio
import json
import unittest
from dataclasses import replace
from unittest.mock import AsyncMock

from violett.prime.actions import (
    ActionError,
    ActionGateway,
    Grant,
    Operation,
    Tool,
    args_hash,
    demo_gateway,
)
from violett.prime.types import ToolCall, UserContext


class GatewayTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.owner = UserContext("a", "first")
        self.other = UserContext("b", "second")
        self.handler = AsyncMock(return_value="saved")
        self.tool = Tool(
            "save",
            "Save a test value",
            {"value": str},
            self.handler,
            lambda args, output: output == "saved",
            operation=Operation.EXECUTE,
            scopes=frozenset({"scratch"}),
            side_effects="Writes a scratch value",
        )
        self.call = ToolCall("save", {"value": 'a\nquoted "value"'})
        self.grant = Grant("save", self.tool.scopes)
        self.gateway = ActionGateway([self.tool], {"a": [self.grant], "b": [Grant("save")]})

    async def test_demo_schema_and_result(self):
        gateway = demo_gateway(("a",))
        good = ToolCall("add", {"a": 9, "b": -3})
        self.assertEqual(await gateway.run(self.owner, good, tainted=True), "6")
        self.assertEqual(args_hash(good), args_hash(ToolCall("add", {"b": -3, "a": 9})))
        for args in (
            {"a": 1},
            {"a": True, "b": 2},
            {"a": 1, "b": 2, "uid": "b"},
            {"a": "2", "b": 2},
            {"a": 2, "b": 2**128},
        ):
            with self.subTest(args=args), self.assertRaisesRegex(ActionError, "invalid_arguments"):
                await gateway.run(self.owner, ToolCall("add", args), tainted=False)

    async def test_discovery_and_execution_require_scope(self):
        self.assertEqual(self.gateway.describe(self.owner), ("save",))
        self.assertEqual(self.gateway.describe(self.other), ())
        preview = self.gateway.check(self.owner, self.call, tainted=False)
        with self.assertRaisesRegex(ActionError, "not_allowed"):
            await self.gateway.run(
                self.other, self.call, tainted=False, approved_digest=preview.digest
            )
        with self.assertRaisesRegex(ActionError, "not_allowed"):
            self.gateway.check(self.owner, ToolCall("undefined", {}), tainted=False)
        self.handler.assert_not_awaited()

    async def test_confirmation_binds_arguments_session_and_taint(self):
        decision = self.gateway.check(self.owner, self.call, tainted=False)
        self.assertTrue(decision.needs_approval)
        self.assertEqual(json.loads(decision.preview)["arguments"], self.call.arguments)
        for user, call, tainted in (
            (self.owner, ToolCall("save", {"value": "changed"}), False),
            (replace(self.owner, session_id="new"), self.call, False),
            (self.owner, self.call, True),
        ):
            with self.assertRaisesRegex(ActionError, "approval_required"):
                await self.gateway.run(user, call, tainted=tainted, approved_digest=decision.digest)
        self.handler.assert_not_awaited()
        await self.gateway.run(
            self.owner, self.call, tainted=False, approved_digest=decision.digest, step_id="job:3"
        )
        self.handler.assert_awaited_once_with(self.owner, self.call.arguments, "job:3")

    async def test_automatic_grants_require_reversibility_and_clean_context(self):
        for operation in (Operation.EXECUTE, Operation.OBSERVE):
            tool = replace(self.tool, operation=operation, outbound=operation == Operation.OBSERVE)
            grants = {"a": [replace(self.grant, automatic=True)]}
            manual = ActionGateway([tool], grants)
            self.assertTrue(manual.check(self.owner, self.call, tainted=False).needs_approval)
            automatic = ActionGateway([replace(tool, reversible=True)], grants)
            self.assertFalse(automatic.check(self.owner, self.call, tainted=False).needs_approval)
            with self.assertRaisesRegex(ActionError, "approval_required"):
                await automatic.run(self.owner, self.call, tainted=True)
        self.handler.assert_not_awaited()

    async def test_handler_receives_immutable_snapshot(self):
        async def check_snapshot(user, args, step_id):
            self.call.arguments["value"] = "changed"
            with self.assertRaises(TypeError):
                args["value"] = "write"
            self.assertNotEqual(args["value"], self.call.arguments["value"])
            return "saved"

        self.handler.side_effect = check_snapshot
        approval = self.gateway.check(self.owner, self.call, tainted=True)
        await self.gateway.run(self.owner, self.call, tainted=True, approved_digest=approval.digest)

    async def test_failure_is_sanitized_and_verification_is_required(self):
        digest = self.gateway.check(self.owner, self.call, tainted=False).digest
        for outcome, code in (
            (RuntimeError("private"), "tool_failed"),
            ("success", "verification_failed"),
            (True, "verification_failed"),
        ):
            self.handler.side_effect = [outcome]
            with self.assertRaisesRegex(ActionError, f"^{code}$"):
                await self.gateway.run(self.owner, self.call, tainted=False, approved_digest=digest)

    async def test_timeout_and_cancellation(self):
        async def stall(*args):
            await asyncio.Event().wait()

        self.handler.side_effect = stall
        gateway = ActionGateway([replace(self.tool, timeout=0.01)], {"a": [self.grant]})
        digest = gateway.check(self.owner, self.call, tainted=False).digest
        with self.assertRaisesRegex(ActionError, "tool_timeout"):
            await gateway.run(self.owner, self.call, tainted=False, approved_digest=digest)
        self.handler.side_effect = asyncio.CancelledError
        with self.assertRaises(asyncio.CancelledError):
            await gateway.run(self.owner, self.call, tainted=False, approved_digest=digest)
