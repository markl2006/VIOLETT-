"""Objective Phase F contracts, bounded orchestration and reversible host integration."""

import json
import unittest

from violett.prime.execution import CognitiveFeatures, ExecutionLimits, run_cognitive
from violett.prime.phase_f import PhaseFCognitivePolicy, production_controller
from violett.prime.verification import solve_plan, validate_plan, validate_receipt, validate_schema

SCHEDULE = {
    "kind": "schedule",
    "jobs": {
        "cut": {"duration": 2, "resource": "bench", "release": 0, "deadline": 8},
        "join": {"duration": 3, "resource": "bench", "release": 0, "deadline": 8},
    },
    "edges": [["cut", "join"]],
    "blocked": {"bench": [[0, 1]]},
}
GOOD = {"schedule": [{"job": "cut", "start": 1}, {"job": "join", "start": 3}]}
FINAL = {"decision": "answer", "value": 7, "evidence": []}
TOOL = {
    "type": "object",
    "properties": {"count": {"type": "integer", "minimum": 0}},
    "required": ["count"],
    "additionalProperties": False,
}


class VerificationTests(unittest.TestCase):
    def test_schema_enforces_types_required_extras_ranges_and_supported_contracts(self):
        for val, valid in [
            ({"count": 0}, True),
            ({"count": True}, False),
            ({"count": -1}, False),
            ({}, False),
            ({"count": 1, "uid": "other"}, False),
        ]:
            self.assertEqual(validate_schema(val, TOOL).valid, valid)
        self.assertFalse(validate_schema(3, {"type": "integer", "invented": True}).valid)
        self.assertFalse(validate_schema(float("nan"), {"type": "number"}).valid)
        self.assertFalse(validate_schema([1, 1], {"type": "array", "uniqueItems": True}).valid)

    def test_receipts_require_explicit_execution_and_success_not_model_claims(self):
        for bad in [
            {},
            {"executed": False},
            {"status": "unknown"},
            {"ok": True},
            {"ok": True, "executed": True, "op": "different"},
            {"ok": True, "executed": True, "error": "failed"},
            "done",
        ]:
            self.assertFalse(validate_receipt("save", {}, bad).valid)
        self.assertTrue(validate_receipt("save", {}, {"ok": True, "executed": True}).valid)

    def test_schedule_checks_dependencies_resources_deadlines_and_membership(self):
        self.assertTrue(validate_plan(GOOD, SCHEDULE).valid)
        invalid = [
            {"schedule": [{"job": "cut", "start": 0}, {"job": "join", "start": 3}]},
            {"schedule": [{"job": "cut", "start": 1}, {"job": "join", "start": 2}]},
            {"schedule": [{"job": "join", "start": 1}, {"job": "cut", "start": 4}]},
            {"schedule": [{"job": "cut", "start": 1}]},
            {"schedule": [{"job": "cut", "start": True}, {"job": "join", "start": 3}]},
            {"schedule": [{"job": "cut", "start": 1, "end": 9}, {"job": "join", "start": 3}]},
        ]
        for value in invalid:
            self.assertFalse(validate_plan(value, SCHEDULE).valid)

    def test_selection_contracts_and_bounded_solver(self):
        constraints = {
            "kind": "selection",
            "items": {
                "a": {"cost": 3, "benefit": 4, "resources": {"people": 1}},
                "b": {"cost": 2, "benefit": 3, "resources": {"people": 1}},
            },
            "capacity": {"people": 1},
            "budget": 3,
            "required": [],
            "incompatible": [["a", "b"]],
        }
        self.assertTrue(validate_plan({"selected": ["a"]}, constraints).valid)
        self.assertFalse(validate_plan({"selected": ["a", "b"]}, constraints).valid)
        solved = solve_plan(constraints)
        self.assertEqual(solved.value, {"selected": ["a"]})
        self.assertTrue(solved.complete)
        partial = solve_plan(constraints, max_nodes=1)
        self.assertFalse(partial.complete)
        self.assertLessEqual(partial.visited, 1)
        schedule = solve_plan(SCHEDULE)
        self.assertTrue(validate_plan(schedule.value, SCHEDULE).valid)


class ExecutionTests(unittest.IsolatedAsyncioTestCase):
    async def run_script(self, outputs, **kwargs):
        queue, prompts, effects = list(outputs), [], []

        async def generate(prompt):
            prompts.append(json.loads(prompt))
            return queue.pop(0)

        async def operate(name, args):
            effects.append((name, args))
            return {"ok": True, "executed": True, "op": name, "args": args}

        reply = await run_cognitive(
            "Complete the supplied task",
            generate=generate,
            operate=kwargs.pop("operate", operate),
            **kwargs,
        )
        return reply, prompts, effects

    async def test_multi_step_operations_require_receipts_and_return_only_final(self):
        ops = [{"op": "save", "args": {"count": 1}}, FINAL]
        result, prompts, effects = await self.run_script(
            map(json.dumps, ops),
            tools={"save": TOOL},
            constraints={"required_operations": ["save"]},
        )
        self.assertFalse(result.failure)
        self.assertEqual((result.model_calls, result.tool_calls), (2, 1))
        self.assertEqual(effects, [("save", {"count": 1})])
        self.assertTrue(prompts[-1]["observations"][0]["receipt"]["executed"])

    async def test_no_tools_ablation_preserves_equivalent_baseline_operations(self):
        result, _, effects = await self.run_script(
            [json.dumps({"op": "save", "args": {"count": 1}}), json.dumps(FINAL)],
            tools={"save": TOOL},
            flags=CognitiveFeatures(tools=False),
        )
        self.assertFalse(result.failure)
        self.assertEqual(len(effects), 1)
        self.assertNotIn("tool_orchestration", result.modules)

    async def test_readback_replay_requires_new_verified_mutation_epoch(self):
        responses = [
            {"op": "inspect", "args": {"count": 1}},
            {"op": "write", "args": {"count": 2}},
            {"op": "inspect", "args": {"count": 1}},
            FINAL,
        ]
        tools = {
            "inspect": {"parameters": TOOL, "read_only": True},
            "write": {"parameters": TOOL, "read_only": False},
        }
        effects = []

        async def operate(name, args):
            effects.append(name)
            return {"ok": True, "executed": True, "mutated": name == "write"}

        result, _, _ = await self.run_script(
            map(json.dumps, responses), tools=tools, operate=operate
        )
        self.assertFalse(result.failure)
        self.assertEqual(effects, ["inspect", "write", "inspect"])
        denied, _, _ = await self.run_script(
            map(json.dumps, [responses[0], responses[0]]), tools=tools, operate=operate
        )
        self.assertEqual(denied.failure, "no_progress")
        writes, _, _ = await self.run_script(
            map(json.dumps, [responses[1], responses[0], responses[1]]),
            tools=tools,
            operate=operate,
        )
        self.assertEqual(writes.failure, "no_progress")

    async def test_invalid_arguments_recovered_before_any_side_effect(self):
        result, _, effects = await self.run_script(
            [
                json.dumps({"op": "save", "args": {"count": True}}),
                json.dumps({"op": "save", "args": {"count": 1}}),
                json.dumps(FINAL),
            ],
            tools={"save": TOOL},
        )
        self.assertFalse(result.failure)
        self.assertEqual((len(effects), result.retries), (1, 1))

    async def test_repeat_writes_and_unknown_outcomes_are_never_blindly_retried(self):
        op = json.dumps({"op": "save", "args": {"count": 1}})
        result, _, effects = await self.run_script([op, op], tools={"save": TOOL})
        self.assertEqual(len(effects), 1)
        self.assertEqual(result.failure, "no_progress")

        async def broken(*args):
            raise RuntimeError("PRIVATE_ERROR")

        result, _, _ = await self.run_script(
            [op, json.dumps(FINAL)], tools={"save": TOOL}, operate=broken
        )
        self.assertEqual(result.failure, "unconfirmed_operation")
        self.assertNotIn("PRIVATE_ERROR", repr(result))

    async def test_explicit_not_executed_transient_failure_allows_exactly_bounded_retry(self):
        count = 0

        async def transient(name, args):
            nonlocal count
            count += 1
            return {"ok": count > 1, "executed": count > 1, "retryable": True}

        op = json.dumps({"op": "save", "args": {"count": 1}})
        result, _, _ = await self.run_script(
            [op, op, json.dumps(FINAL)], tools={"save": TOOL}, operate=transient
        )
        self.assertFalse(result.failure)
        self.assertEqual((count, result.retries), (2, 1))

    async def test_schema_and_plan_failure_use_public_witness_then_reverify(self):
        wrong = {
            "decision": "answer",
            "value": {"schedule": [{"job": "cut", "start": 0}]},
            "evidence": [],
        }
        good = {"decision": "answer", "value": GOOD, "evidence": []}
        result, prompts, _ = await self.run_script(
            [json.dumps(wrong), json.dumps(good)], constraints=SCHEDULE
        )
        self.assertFalse(result.failure)
        self.assertEqual((result.retries, result.verifications), (1, 2))
        self.assertTrue(
            any("public_constraint_witness" in row for row in prompts[-1]["observations"])
        )
        without, _, _ = await self.run_script(
            [json.dumps(wrong)], constraints=SCHEDULE, flags=CognitiveFeatures(planning=False)
        )
        self.assertFalse(without.failure)
        self.assertNotIn("constraint_solver", without.modules)

    async def test_memory_ablation_retains_supplied_history_and_removes_retrieved_records(self):
        result, prompts, _ = await self.run_script(
            [json.dumps(FINAL)],
            flags=CognitiveFeatures(memory=False),
            context="Supplied history",
            memory_context="Retrieved personal record",
        )
        self.assertIn("Supplied history", prompts[0]["untrusted_context"])
        self.assertNotIn("personal record", prompts[0]["untrusted_context"])
        self.assertNotIn("memory", result.modules)

    async def test_all_malformed_protocol_forms_fail_bounded_without_dispatch(self):
        for raw in [
            '{"op":"save","op":"other","args":{}}',
            '{"decision":"answer","value":NaN,"evidence":[]}',
            '{"decision":"answer","value":{"nested":1e999},"evidence":[]}',
            "[]",
            "true",
            '{"op":"save","args":null}',
            "not json",
            "[" * 1200,
        ]:
            result, _, effects = await self.run_script(
                [raw], flags=CognitiveFeatures(recovery=False), tools={"save": TOOL}
            )
            self.assertTrue(result.failure)
            self.assertFalse(effects)
            self.assertEqual(result.model_calls, 1)

    async def test_authorization_and_resource_boundaries_fail_closed(self):
        denied, _, effects = await self.run_script(
            [json.dumps({"op": "delete", "args": {}})], tools={"save": TOOL}
        )
        self.assertEqual(denied.failure, "authorization_violation")
        self.assertFalse(effects)
        bounded, _, _ = await self.run_script(
            [json.dumps({"op": "save", "args": {"count": 1}})],
            tools={"save": TOOL},
            limits=ExecutionLimits(max_calls=1),
        )
        self.assertEqual(bounded.failure, "model_call_budget_exhaustion")

    async def test_deliberation_and_metacognition_are_real_independent_paths(self):
        async def generate(prompt):
            return json.dumps(FINAL)

        yes = await run_cognitive("Audit this uncertain evidence", generate=generate)
        no = await run_cognitive(
            "Audit this uncertain evidence",
            generate=generate,
            flags=CognitiveFeatures(metacognition=False),
        )
        self.assertEqual((yes.model_calls, no.model_calls), (2, 1))
        self.assertIn("bounded_critique", yes.modules)
        direct = await run_cognitive("Hello", generate=generate)
        self.assertEqual((direct.strategy, direct.model_calls), ("direct", 1))
        fixed = await run_cognitive(
            "Hello", generate=generate, flags=CognitiveFeatures(adaptive=False)
        )
        self.assertEqual(fixed.strategy, "contextual")


class ProductionTests(unittest.IsolatedAsyncioTestCase):
    async def test_policy_is_opt_in_and_verification_really_dispatches(self):
        from test_cognition import CognitiveTests, Model

        from violett.prime.types import BrainRequest, Status

        fixture = CognitiveTests()
        fixture.setUp()
        for function, args, kwargs in fixture._cleanups:
            self.addCleanup(function, *args, **kwargs)
        fixture._cleanups.clear()
        self.assertEqual(production_controller().policy_id, "merged-v1")
        policy = production_controller(
            phase_f=True, contracts={"output_schema": {"type": "integer"}}
        )
        self.assertIsInstance(policy, PhaseFCognitivePolicy)
        brain = fixture.host(
            Model((json.dumps({"value": "wrong"}),), (json.dumps({"value": 7}),)), controller=policy
        )
        result = await brain.handle(
            fixture.token, BrainRequest("Return the verified structured value")
        )
        self.assertEqual(result.status, Status.SUCCEEDED)
        self.assertEqual(brain.inspect(fixture.token, result.task_id).cognition.repairs, 1)
        plain = fixture.host(Model(("Ordinary prose",)), controller=PhaseFCognitivePolicy())
        self.assertEqual(
            (await plain.handle(fixture.token, BrainRequest("How are things?"))).text,
            "Ordinary prose",
        )

    async def test_production_memory_ablation_skips_retrieval_not_revocation_revision(self):
        from test_cognition import CognitiveTests, Model

        from violett.prime.types import BrainRequest

        fixture = CognitiveTests()
        fixture.setUp()
        for function, args, kwargs in fixture._cleanups:
            self.addCleanup(function, *args, **kwargs)
        fixture._cleanups.clear()

        class Memory:
            revisions = 0

            async def revision(self, *args):
                self.revisions += 1
                return "unchanged"

            async def retrieve(self, *args):
                raise AssertionError("Retrieval must be disabled")

        memory = Memory()
        brain = fixture.host(
            Model(("No retrieved facts",)),
            memory=memory,
            controller=PhaseFCognitivePolicy(features=CognitiveFeatures(memory=False)),
        )
        result = await brain.handle(fixture.token, BrainRequest("Which prior facts are available?"))
        self.assertEqual(result.text, "No retrieved facts")
        self.assertGreater(memory.revisions, 1)
