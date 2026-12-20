"""Parity, capability denial, instrumentation and host teardown with injected providers."""

import asyncio
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import IsolatedAsyncioTestCase
from unittest.mock import patch

from benchmarks.phase_e.prime import respond
from benchmarks.phase_e.schema import Observation
from violett.prime.access import TestSessions, provision
from violett.prime.actions import ActionGateway
from violett.prime.brain import BrainDependencies, PrimeBrain
from violett.prime.demo import FixtureNotes
from violett.prime.metacognition import MetacognitivePolicy
from violett.prime.routing import ModelError, ModelRouter
from violett.prime.types import BrainRequest, Budget, Finish, Status, ToolCall
from violett.prime.work import SQLiteWorkStore

_BUDGET = Budget(context_tokens=6144)
_REQUEST = "Give the orchid count as an integer."
_ANSWER = '{"decision":"answer","value":5,"evidence":[]}'
_EMPTY = Observation(_REQUEST, (), ())


class Fixed:
    name = "injected"
    low_latency = True
    cloud = False
    reserve_micros = 0
    supports_tools = True

    def __init__(self, answer=_ANSWER):
        self.answer = answer
        self.inputs = []
        self.features = {}

    async def stream(self, prompt, budget):
        self.inputs.append(prompt)
        if isinstance(self.answer, Exception):
            raise self.answer
        yield self.answer
        yield Finish("stop", 101, 16)


async def _reference(arm, provider):
    """Run the actual executive directly without the observer or benchmark adapter."""
    with TemporaryDirectory() as directory:
        sessions = TestSessions(("lab", "peer"))
        key = sessions.issue("lab")
        brain = PrimeBrain(
            BrainDependencies(
                sessions,
                SQLiteWorkStore(provision(Path(directory), sessions)),
                FixtureNotes({}),
                ModelRouter((provider,)),
                ActionGateway((), {}),
                budget=_BUDGET,
                controller=MetacognitivePolicy() if arm == "F" else None,
            )
        )
        try:
            result = await brain.handle(key, BrainRequest(_REQUEST))
            assert result.status == Status.SUCCEEDED
            return result.text
        finally:
            await brain.shutdown()
            sessions.revoke(key)


class PrimeAdapterTests(IsolatedAsyncioTestCase):
    async def test_observer_leaves_prompts_and_outputs_unchanged(self):
        for arm in ("E", "F"):
            reference, observed = Fixed(), Fixed()
            expected = await _reference(arm, reference)
            actual = await respond(arm, _EMPTY, _REQUEST, observed, _BUDGET)
            self.assertEqual(expected, actual)
            self.assertEqual(reference.inputs, observed.inputs)
            for key in ("prime_plans", "prime_retrieval", "prime_profile", "prime_verification"):
                self.assertEqual(observed.features[key], 1)
            self.assertEqual("prime_metacognition" in observed.features, arm == "F")
            self.assertEqual("prime_planning_stages" in observed.features, arm == "F")

    async def test_only_full_retrieves_and_no_note_or_credential_survives(self):
        roots, issued = [], []
        original = TestSessions.issue

        def issue(sessions, account):
            credential = original(sessions, account)
            issued.append((sessions, credential))
            return credential

        def record_path(path, sessions):
            roots.append(path)
            return provision(path, sessions)

        observation = Observation(_REQUEST, (("N34", "The orchid count is five."),), ())
        with patch("benchmarks.phase_e.prime.provision", record_path), patch.object(
            TestSessions, "issue", issue
        ):
            for arm, obs in (("F", observation), ("E", observation), ("F", _EMPTY)):
                meter = Fixed()
                await respond(arm, obs, _REQUEST, meter, _BUDGET)
                retrieved = arm == "F" and bool(obs.notes)
                self.assertEqual("orchid count is five" in meter.inputs[0].context, retrieved)
                self.assertEqual(meter.features.get("prime_context_sources", 0), int(retrieved))
                self.assertNotIn("N34", str(meter.features))
        self.assertEqual(len(set(roots)), 3)
        self.assertFalse(any(path.exists() for path in roots))
        for sessions, credential in issued:
            with self.assertRaises(PermissionError):
                sessions.authenticate(credential)

    async def test_no_native_tools_even_when_simulation_permits_json(self):
        obs = Observation(_REQUEST, (), ("read",))
        proposal = '{"op":"read","args":{"id":"x"}}'
        for arm in ("E", "F"):
            meter = Fixed(proposal)
            self.assertEqual(await respond(arm, obs, _REQUEST, meter, _BUDGET), proposal)
            self.assertFalse(meter.inputs[0].definitions)
            self.assertFalse(meter.inputs[0].tools)
            with self.assertRaisesRegex(ModelError, "not_allowed"):
                await respond(arm, obs, _REQUEST, Fixed(ToolCall("read", {"id": "x"})), _BUDGET)

    async def test_failure_and_cancellation_release_resources(self):
        ready = asyncio.Event()

        class Stall(Fixed):
            async def stream(self, prompt, budget):
                ready.set()
                await asyncio.Event().wait()
                yield _ANSWER

        with TemporaryDirectory() as parent:

            def temp(**kwargs):
                return TemporaryDirectory(dir=parent, **kwargs)

            with patch("benchmarks.phase_e.prime.TemporaryDirectory", temp):
                with self.assertRaisesRegex(ModelError, "provider_timeout"):
                    provider = Fixed(ModelError("provider_timeout"))
                    await respond("F", _EMPTY, _REQUEST, provider, _BUDGET)
                self.assertEqual(list(Path(parent).iterdir()), [])
                worker = asyncio.create_task(respond("E", _EMPTY, _REQUEST, Stall(), _BUDGET))
                await asyncio.wait_for(ready.wait(), 5)
                worker.cancel()
                with self.assertRaises(asyncio.CancelledError):
                    await worker
                self.assertEqual(list(Path(parent).iterdir()), [])

    async def test_closed_configuration(self):
        modes = (("C", False, _REQUEST), ("F", True, _REQUEST), ("E", False, "t" * 9000))
        for mode, cloud, text in modes:
            provider = Fixed()
            provider.cloud = cloud
            with self.assertRaises(ModelError):
                await respond(mode, _EMPTY, text, provider, _BUDGET)
            self.assertFalse(provider.inputs)
