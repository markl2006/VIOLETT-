"""Injected decisions test the shared harness, never the intelligence of Qwen."""

import asyncio
import unittest
from copy import deepcopy
from dataclasses import replace

from benchmarks.phase_e.dataset import generate, sanity
from benchmarks.phase_e.runner import ARMS, manifest, reconcile, render, schedule, trial
from benchmarks.phase_e.schema import canonical
from benchmarks.phase_e.statistics import summarize
from violett.prime.types import Finish


def answer(value):
    return canonical({"decision": "answer", "value": value, "evidence": []})


class Script:
    def __init__(self, *items, usage=(100, 25)):
        self.items = iter(items)
        self.inputs = []
        self.usage = usage

    async def stream(self, prompt, budget):
        self.inputs.append(prompt.messages)
        item = next(self.items)
        if item is None:
            await asyncio.sleep(1)
        yield item
        yield Finish("stop", *self.usage)


class Runner(unittest.IsolatedAsyncioTestCase):
    def test_schedule_and_missing_data(self):
        tasks = generate()
        plan = schedule(tasks, 2)
        self.assertEqual(plan, schedule(tasks, 2))
        self.assertNotEqual(plan, schedule(tasks, 2, 42))
        self.assertEqual(len(plan), 902)
        self.assertEqual(len({(n, t.id, a) for n, t, a in plan}), 902)
        for n, t, a in plan:
            if t.case.tools:
                self.assertNotIn(a, ("A", "A2", "B"))
            if t.case.day == 1 and t.family == "G":
                start = plan.index((n, t, a))
                self.assertEqual(
                    [(x.case.day, arm) for _, x, arm in plan[start : start + 5]],
                    [(day, a) for day in range(1, 6)],
                )
        missing = reconcile(plan, [])
        self.assertTrue(all(r["failure"] == "missing_trial" and not r["success"] for r in missing))
        self.assertEqual(summarize(missing)["contrasts"]["C"]["pairs"], 120)
        with self.assertRaises(ValueError):
            reconcile(plan, missing + [missing[0]])
        with self.assertRaises(ValueError):
            manifest(tasks, "main", "practical")

    async def test_all_arms_both_orders_and_no_oracle(self):
        task = sanity()[0]
        for order in (ARMS, ARMS[::-1]):
            rows = []
            for arm in order:
                script = Script(answer(24), answer(24))
                rows.append(await trial(script, task, arm, 1))
                self.assertTrue(rows[-1]["success"], rows[-1])
                self.assertEqual(len(script.inputs), 2 if arm == "D" else 1)
                self.assertNotIn("24", str(script.inputs[0]))
            stats = summarize(rows)
            self.assertTrue(stats["aa_ok"])
            self.assertEqual(stats["aa"]["difference"], 0)
        wrong_review = await trial(Script(answer(24), answer(99)), task, "D", 1)
        self.assertFalse(wrong_review["success"])

    async def test_shared_tools_and_reset(self):
        task = next(t for t in generate() if t.case.kind == "recover")
        initial = deepcopy(task.case.state)
        target = initial["transient"]
        operation = canonical({"op": "finish", "args": {"id": target}})
        with self.assertRaises(ValueError):
            await trial(Script(), task, "B", 1)
        for arm in ("C", "D", "E", "F", "C"):
            script = Script(operation, operation, answer(target), answer(target))
            row = await trial(script, task, arm, 1)
            self.assertTrue(row["success"], row)
            self.assertEqual(row["operations"], ["finish", "finish"])
            self.assertEqual(row["metrics"]["recovered"], 1)
            self.assertEqual(task.case.state, initial)
            self.assertNotIn(target, canonical(row))
        failed = await trial(Script(answer(target)), task, "C", 1)
        self.assertEqual(failed["failure"], "incomplete_plan")

    async def test_timeout_missing_usage_and_caps(self):
        task = sanity()[0]
        row = await trial(Script(None), replace(task, seconds=0.01), "A", 1)
        self.assertEqual(row["failure"], "timeout")
        self.assertIsNone(row["calls"][0]["output_tokens"])
        for usage, reason in (
            ((None, 1), "infrastructure_failure"),
            ((60, 2050), "budget_exceeded"),
        ):
            row = await trial(Script(answer(24), usage=usage), task, "A", 1)
            self.assertEqual(row["failure"], reason)
        for mode in ("practical", "equal_budget"):
            row = await trial(Script(answer(24), answer(24), usage=(4300, 32)), task, "D", 1, mode)
            self.assertEqual(row["success"], mode == "practical")
        row = await trial(Script('{"op":"erase","args":{}}'), sanity()[-1], "C", 1)
        self.assertEqual(row["failure"], "incorrect_tool_choice")
        self.assertNotIn("erase", canonical(row))

    async def test_custodian_gate_blocks_even_injected_model(self):
        from test_diagnostics import DIGEST, Fixture, ram

        from benchmarks.phase_e.evaluate import evaluate
        from violett.prime.routing import ModelError

        f = Fixture()
        for options in (
            {"partition": "heldout"},
            {"partition": "heldout", "frozen": ({}, bytes(32), 0)},
        ):
            with self.assertRaises((ValueError, ModelError)):
                await evaluate(
                    f.provider,
                    DIGEST,
                    commit="a" * 40,
                    live=True,
                    sample=f.sample,
                    memory=ram,
                    **options,
                )
        self.assertEqual(f.calls, [])

    def test_information_parity(self):
        task = generate()[0]
        for arm in ARMS:
            text = render(task.observe(), arm)
            self.assertNotIn(task.case.truth["private"], text)
            for note in task.case.notes.items():
                self.assertIn(canonical(note), text)
        self.assertEqual(render(task.observe(), "A"), render(task.observe(), "A2"))
