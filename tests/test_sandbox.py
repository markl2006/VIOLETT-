import asyncio
import sys
import unittest
from dataclasses import replace
from unittest.mock import patch

from violett.prime.retrieval_lab import Evaluation, Observation
from violett.prime.sandbox import Sandbox


class SandboxTests(unittest.IsolatedAsyncioTestCase):
    @unittest.skipUnless(sys.platform in {"linux", "darwin"}, "No isolation profile")
    async def test_fresh_process_and_replay(self) -> None:
        lab = Sandbox()
        first = await lab.run("observe", 263)
        self.assertIsInstance(first.result, Observation)
        self.assertGreater(first.cpu_ms, 0)
        score = (await lab.run("evaluate", 263, "verified_first")).result
        assert isinstance(score, Evaluation)
        self.assertTrue((await lab.run("verify", 263, score.candidate, score)).result)
        altered = replace(score, baseline=0)
        self.assertFalse((await lab.run("verify", 263, score.candidate, altered)).result)

    async def test_no_command_or_unconfined_fallback(self) -> None:
        lab = Sandbox()
        with patch("sys.platform", "win32"), self.assertRaises(PermissionError):
            await lab.run("observe", 1)
        with patch("sys.platform", "darwin"), patch("asyncio.create_subprocess_exec") as start:
            for op, arg in (("exec", ""), ("evaluate", "../vault"), ("observe", "file")):
                with self.assertRaises(PermissionError):
                    await lab.run(op, 1, arg)
            with self.assertRaises(ValueError):
                await lab.run("observe", -1)
            start.assert_not_called()

    @unittest.skipUnless(sys.platform in {"linux", "darwin"}, "No isolation profile")
    async def test_deadline(self) -> None:
        async def hanging(data: bytes) -> bytes:
            await asyncio.sleep(10)
            return b""

        with (
            patch("violett.prime.sandbox._process", hanging),
            patch("violett.prime.sandbox.SECONDS", 0.01),
        ):
            with self.assertRaises(TimeoutError):
                await Sandbox().run("observe", 0)
