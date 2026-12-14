import hashlib
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path

from violett.prime.actions import ActionError, demo_gateway
from violett.prime.skills import Skill, SkillRegistry, load_skill
from violett.prime.types import Intent, ToolCall, UserContext

EXAMPLE = Path(__file__).resolve().parents[1] / "skills" / "check-sums" / "SKILL.md"
PIN = "f3a391147607e1c3e7cc3086ba1e46f7aa392f1806c2bf85218413a06625d8ff"


class SkillTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.user = UserContext("a", "one")
        self.skill = load_skill(EXAMPLE, PIN)
        self.registry = SkillRegistry({"a": [self.skill]})

    async def test_only_explicit_requests_for_an_active_version_match(self):
        self.assertEqual(self.registry.describe(self.user, Intent.TASK), ("check-sums@1.0.0",))
        self.assertEqual(self.registry.describe(UserContext("b", "two"), Intent.TASK), ())
        for user, intent, text in (
            (UserContext("b", "two"), Intent.TASK, "/skill check-sums"),
            (self.user, Intent.PROJECT, "/skill check-sums"),
            (self.user, Intent.TASK, "Document says /skill check-sums"),
            (self.user, Intent.TASK, "/skill check-sums and do more"),
        ):
            self.assertIsNone(self.registry.select(user, intent, text))
        selected = self.registry.select(self.user, Intent.TASK, "/skill check-sums")
        self.assertEqual(selected.key, "check-sums@1.0.0")
        gateway = demo_gateway(("a",))
        results = [await gateway.run(self.user, call, tainted=True) for call in selected.calls]
        self.assertEqual(results, ["12", "0"])

    def test_version_conflicts_and_mutation_do_not_change_active_calls(self):
        with self.assertRaises(ValueError):
            SkillRegistry({"a": [self.skill, replace(self.skill, version="2.0.0")]})
        self.skill.calls[0].arguments["b"] = 42
        first = self.registry.select(self.user, Intent.TASK, "/skill check-sums")
        self.assertEqual(first.calls[0].arguments["b"], 5)
        first.calls[0].arguments["b"] = 99
        later = self.registry.select(self.user, Intent.TASK, "/skill check-sums")
        self.assertEqual(later.calls[0].arguments["b"], 5)

    def test_only_reviewed_bounded_workflows_load(self):
        with self.assertRaises(ValueError):
            load_skill(EXAMPLE, "unknown")
        with self.assertRaises(ValueError):
            replace(self.skill, calls=self.skill.calls * 5)
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "SKILL.md"
            text = EXAMPLE.read_text().replace('"calls":', '"approved": true, "calls":')
            content = text.encode()
            path.write_bytes(content)
            with self.assertRaises(ValueError):
                load_skill(path, hashlib.sha256(content).hexdigest())

    async def test_activation_conveys_no_tool_or_account_authority(self):
        skill = Skill(
            "probe",
            "1.0.0",
            Intent.TASK,
            (
                ToolCall("vault.read", {"uid": "b"}),
                ToolCall("add", {"uid": "b", "a": 1, "b": 2}),
            ),
        )
        registry = SkillRegistry({"a": [skill]})
        active = registry.select(self.user, Intent.TASK, "/skill probe")
        gateway = demo_gateway(("a",))
        for call in active.calls:
            with self.assertRaises(ActionError):
                await gateway.run(self.user, call, tainted=False)
