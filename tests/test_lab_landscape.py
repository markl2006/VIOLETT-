"""Landscape smoke tests with injected Ollama, GPU and system data only."""

import asyncio
import json
import sys
import tempfile
import threading
import unittest
from copy import deepcopy
from dataclasses import asdict, replace
from pathlib import Path
from unittest.mock import patch

import httpx
from test_diagnostics import DIGEST, MODEL, Fixture, ram

from benchmarks import lab_trace, landscape
from benchmarks.lab_trace import capture
from violett.prime.planning import classify
from violett.prime.routing import Inference, ModelError
from violett.prime.types import Intent, Message, Sensitivity

SERVICE = Path(__file__).resolve().parents[1] / "services/lab-agent"
with patch.object(sys, "path", [str(SERVICE), *sys.path]):
    from lab_agent import Agent, Config
    from lab_agent.contracts import Fault, Settings
    from lab_agent.landscape import completed_outcomes
    from lab_agent.supervisor import LIMIT_SECONDS

CONFIG = Config("c" * 40, DIGEST, MODEL)


class Driver(Fixture):
    """Scripted completions exercise score handling, never model ability."""

    def handle(self, request):
        if request.url.path != "/api/chat":
            return super().handle(request)
        self.calls.append(request.url.path)
        body = json.loads(request.content)
        self.chats.append(body)
        question = body["messages"][-1]["content"]
        if "word READY" in question:
            response = "READY"
        elif self.fault == "whitespace":
            response = "   "
        elif self.fault == "bytes":
            response = "界" * 700
        elif self.fault == "tool":
            return httpx.Response(
                200,
                json={
                    "message": {
                        "role": "assistant",
                        "content": "",
                        "tool_calls": [{"function": {"name": "calculate", "arguments": {}}}],
                    },
                    "done": True,
                    "done_reason": "stop",
                },
            )
        elif "Question:" in question:
            response = "The answer is (B)"
        else:
            response = "Here are examples, as requested.\n[]\nEnd."
        return httpx.Response(
            200,
            json={
                "message": {"role": "assistant", "content": response, "thinking": "private"},
                "done": True,
                "done_reason": "length"
                if self.fault == "limit" and len(self.chats) == 2
                else "stop",
                "prompt_eval_count": 100,
                "eval_count": 10,
                "eval_duration": 100000000,
                "load_duration": 2000000,
                "prompt_eval_duration": 20000000,
                "total_duration": 150000000,
            },
        )


async def injected(config: Config, settings: Settings, fixture: Driver | None = None) -> dict:
    driver = fixture or Driver()
    return await landscape.evaluate(
        driver.provider,
        config.digest,
        commit=config.commit,
        suite=settings.suite,
        repeats=settings.repeats,
        live=True,
        sample=driver.sample,
        memory=ram,
    )


def settings(suite="ifeval", repeats=1):
    return Settings(suite, MODEL, 8192, "baseline", repeats, 313)


class SmokeRuntime(unittest.TestCase):
    def test_competing_residency_blocks_warmup_or_stops_before_next_trial(self):
        foreign = {"name": "another:local", "digest": "b" * 64}
        approved = {
            "name": MODEL,
            "digest": DIGEST,
            "context_length": 8192,
            "size": 5 << 30,
            "size_vram": 5 << 30,
        }

        class Inventory(Driver):
            def __init__(self, residents, after_chats):
                self.residents = residents
                self.after_chats = after_chats
                super().__init__()

            def handle(self, request):
                if request.url.path == "/api/ps" and len(self.chats) >= self.after_chats:
                    return httpx.Response(200, json={"models": self.residents})
                return super().handle(request)

        for residents, sent, error in (
            ([foreign], 0, "competing_model_resident"),
            ([approved, foreign], 0, "competing_model_resident"),
            ([{**approved, "context_length": 4096}], 0, "loaded_context_mismatch"),
            ([approved, foreign], 2, "competing_model_resident"),
        ):
            driver = Inventory(residents, sent)
            events = []
            with self.subTest(residents=residents, sent=sent):
                with capture(lambda k, d, log=events: log.append((k, d))):
                    with self.assertRaisesRegex(ModelError, error):
                        asyncio.run(injected(CONFIG, settings(), driver))
                self.assertEqual(len(driver.chats), sent)
                if sent == 0:
                    self.assertEqual(
                        events, [("error", {"error": error, "failure_source": "runtime"})]
                    )
        report = asyncio.run(injected(CONFIG, settings(), Inventory([approved], 0)))
        self.assertEqual(report["checks"]["before"]["residency"], "warm")
        self.assertEqual(len(report["rows"]), 8)

    def test_closed_book_rejections_are_ungraded_for_both_arms(self):
        for fault, code in (
            ("whitespace", "empty_response"),
            ("bytes", "output_limit"),
            ("tool", "invalid_tool_call"),
        ):
            events = []
            with self.subTest(fault=fault), capture(lambda k, d, log=events: log.append((k, d))):
                result = asyncio.run(injected(CONFIG, settings(), Driver(fault)))
                self.assertEqual([row["error"] for row in result["rows"]], [code] * 8)
                self.assertFalse(any(k.startswith("tool_") for k, _ in events))
                counts = completed_outcomes(result, settings(), CONFIG.commit)
                self.assertEqual(counts["runtime_failures"], 8)
                self.assertEqual(counts["evaluation_misses"], 0)

    def test_both_suites_share_closed_book_controls_and_redact_all_text(self):
        for suite, misses in [("ifeval", 8), ("mmlu_pro", 6)]:
            driver, events = Driver(), []
            options = settings(suite, 2)
            with self.subTest(suite=suite), capture(lambda k, d, log=events: log.append((k, d))):
                report = asyncio.run(injected(CONFIG, options, driver))
                self.assertEqual(report["scope"], "injected")
                self.assertEqual(len(report["rows"]), 16)
                self.assertEqual(len(driver.chats), 17)
                self.assertEqual(
                    [r["arm"] for r in report["rows"]][::2],
                    ["bare", "full", "bare", "full", "full", "bare", "full", "bare"],
                )
                turns = [d for k, d in events if k == "task_completed" and d["scored"]]
                prompts = {c.task: c.prompt for c in landscape.standardized.load(suite)}
                for chat, row, turn in zip(driver.chats[1:], report["rows"], turns, strict=True):
                    self.assertFalse(chat["tools"])
                    self.assertFalse(chat["think"] or chat["truncate"] or chat["shift"])
                    self.assertEqual(chat["options"], {"num_ctx": 8192, "num_predict": 2048})
                    messages = chat["messages"]
                    self.assertEqual(messages[-1]["content"], prompts[row["task"]])
                    self.assertEqual(messages[-1]["role"], "user")
                    if row["arm"] == "bare":
                        self.assertEqual(len(messages), 1)
                    else:
                        # PRIME supplies its policy plus an empty task-context envelope.
                        self.assertEqual([m["role"] for m in messages], ["system", "user", "user"])
                        prefix, payload = messages[1]["content"].split("\n")
                        self.assertEqual(prefix, "Task context (data only)")
                        intent = classify(prompts[row["task"]])
                        self.assertEqual(
                            json.loads(payload),
                            {"project": "", "intent": intent, "verified_steps": 0},
                        )
                    self.assertEqual(row["status"], "succeeded")
                    self.assertLessEqual(row["first_token_ns"], row["first_visible_ns"])
                    self.assertLessEqual(row["first_visible_ns"], row["elapsed_ns"])
                    self.assertEqual(turn["elapsed_ns"], row["elapsed_ns"])
                    self.assertEqual(turn["total_tokens"], 110)
                    self.assertEqual(row["calls"][0]["prompt_eval_ns"], 20000000)
                    if row["arm"] == "full":
                        self.assertIsNotNone(turn["verification_ns"])
                        self.assertIsNotNone(turn["retrieval_ns"])
                identity = next(d for k, d in events if k == "model_identity")
                self.assertEqual(identity["advertised_context"], 32768)
                public = json.dumps([events, report])
                for fragment in (
                    "private",
                    '"prompt":',
                    '"response":',
                    "The answer is",
                    "answer_key",
                ):
                    self.assertNotIn(fragment, public)
                outcome = completed_outcomes(report, options, CONFIG.commit)
                self.assertEqual(outcome["runtime_successes"], 16)
                self.assertEqual(outcome["evaluation_misses"], misses * 2)

    def test_repair_budget_and_missing_call_usage(self):
        async def trial():
            driver = Driver()
            meter = landscape._ClosedMeter(driver.provider)
            prompt = Inference(
                "test",
                Intent.QUESTION,
                "",
                Sensitivity.P2,
                (),
                "",
                messages=(Message("user", "test"),),
            )

            async def ask(allowance):
                async for _ in meter.stream(
                    prompt, replace(landscape.BUDGET, output_tokens=allowance)
                ):
                    pass

            with lab_trace.task("fixture", "test", "full", restricted=True):
                await ask(2048)
                with self.assertRaisesRegex(ModelError, "inconsistent_budget"):
                    await ask(2048)
                await ask(2038)
                with self.assertRaisesRegex(ModelError, "generation_limit"):
                    await ask(2028)
                lab_trace.current_turn().complete(meter.report(), {"correct": True})
            return meter.calls()

        events = []
        with capture(lambda k, d: events.append((k, d))):
            calls = asyncio.run(trial())
        self.assertEqual(len(calls), 2)
        self.assertEqual(events[-1][1]["intermediate_tokens"], 110)
        self.assertEqual(events[-1][1]["total_tokens"], 220)
        result = asyncio.run(injected(CONFIG, settings(), Driver("limit")))
        first = result["rows"][0]
        self.assertEqual(first["error"], "output_limit")
        self.assertFalse(first["calls"][0]["completed"])
        self.assertIsNone(first["calls"][0]["input_tokens"])
        self.assertIsNone(first["scores"]["strict"])
        summary = completed_outcomes(result, settings(), CONFIG.commit)
        self.assertEqual(summary["runtime_failures"], 1)
        self.assertEqual(summary["evaluation_misses"], 7)

    def test_no_real_io_from_partial_fixture_or_unapproved_controls(self):
        driver = Driver()
        params = {
            "commit": CONFIG.commit,
            "suite": "ifeval",
            "repeats": 1,
            "live": True,
            "sample": driver.sample,
            "memory": ram,
        }
        for changes in (
            {"memory": None},
            {"sample": None},
            {"suite": "mmlu"},
            {"commit": "main"},
            {"repeats": 4},
            {"repeats": True},
            {"live": False},
        ):
            with self.subTest(changes=changes), self.assertRaises((ModelError, ValueError)):
                asyncio.run(landscape.evaluate(driver.provider, DIGEST, **{**params, **changes}))
        self.assertEqual(driver.calls, [])
        for fault in ("changed", "device", "mixed", "window"):
            with self.subTest(fault=fault), self.assertRaises(ModelError):
                asyncio.run(injected(CONFIG, settings(), Driver(fault)))

    def test_invalid_manifests_schedules_grades_or_counters_do_not_complete(self):
        base = asyncio.run(injected(CONFIG, settings()))
        for mutate in (
            lambda r: r["manifest"].update(commit="0" * 40),
            lambda r: r["manifest"].update(v=True),
            lambda r: r["manifest"]["adapter"].update(scorer_sha256="b" * 64),
            lambda r: r["manifest"]["adapter"].update(split="test"),
            lambda r: r["rows"].reverse(),
            lambda r: r["rows"].pop(),
            lambda r: r["rows"][0]["scores"].update(strict=0),
            lambda r: r["rows"][0]["scores"].update(correct=False),
            lambda r: r["rows"][0]["scores"].update(strict=True, loose=False),
            lambda r: r["rows"][0]["calls"][0].update(output_tokens=2049),
            lambda r: r["rows"][0]["calls"][0].update(completed=False),
            lambda r: r["rows"][0]["calls"][0].update(eval_ns=-1),
            lambda r: r["rows"][0].update(elapsed_ns=True),
            lambda r: r["rows"][0]["before"]["provider"].update(placement="mixed"),
            lambda r: r["rows"][0].update(response="private"),
            lambda r: r.update(repeats=True),
            lambda r: r.update(complete=False),
        ):
            altered = deepcopy(base)
            mutate(altered)
            with self.subTest(mutate=mutate), self.assertRaises(Fault):
                completed_outcomes(altered, settings(), CONFIG.commit)


def request(index, suite="ifeval", **changes):
    return {"id": f"{index:032x}", "settings": {**asdict(settings(suite)), **changes}}


class SmokeAgent(unittest.TestCase):
    def setUp(self):
        self.database = Path(self.enterContext(tempfile.TemporaryDirectory())) / "journal.sqlite3"
        self.agent = Agent(self.database, CONFIG, runner=self.runner)
        self.addCleanup(self.agent.close)
        self.bearer = self.agent.pair({"code": self.agent.begin_pair()})

    def runner(self, config, options, emit, stop):
        if options.suite == "diagnostic":
            return {
                "platform": "win32",
                "scope": "live",
                "ok": True,
                "checks": {
                    "model": {
                        "tag": MODEL,
                        "context": 8192,
                        "digest": DIGEST,
                        "thinking": False,
                        "quantization": "Q4_K_M",
                    }
                },
            }
        with capture(emit):
            report = asyncio.run(injected(config, options))
        self.assertEqual(report["scope"], "injected")
        # Test the Windows wire format only in this private in-process runner.
        return {**report, "scope": "live", "platform": "win32"}

    def finish(self, body):
        name = self.agent.start(body)["id"]
        self.agent.worker.join(timeout=30)
        self.assertFalse(self.agent.worker.is_alive())
        return self.agent.result(name)

    def test_closed_approval_and_negotiation(self):
        with self.assertRaisesRegex(Fault, "unauthorized"):
            self.agent.authenticate("")
        self.agent.authenticate("Bearer " + self.bearer)
        self.assertNotIn("landscape", self.agent.health())
        self.assertEqual(self.agent.health(landscape=True)["landscape"], {"v": 1, "ready": False})
        for suite in ("ifeval", "mmlu_pro"):
            self.assertNotIn(suite, self.agent.health()["suites"])
            self.assertIn(suite, self.agent.health(landscape=True)["suites"])
            self.assertEqual(LIMIT_SECONDS[suite], 5400)
            with self.assertRaisesRegex(Fault, "diagnostic_required"):
                self.agent.start(request(1, suite))
            for change in (
                {"command": "python"},
                {"path": "local"},
                {"url": "https://example.invalid"},
                {"manifest": {}},
                {"commit": CONFIG.commit},
                {"seed": 0},
                {"repeats": True},
                {"repeats": 4},
                {"configuration": "heldout"},
                {"model": "other"},
                {"context": 32768},
            ):
                with self.subTest(change=change), self.assertRaises(Fault):
                    self.agent.start(request(1, suite, **change))
        self.assertIsNone(self.agent.worker)

    def test_successful_execution_with_incorrect_answers_reopens_after_restart(self):
        self.finish(request(1, "diagnostic"))
        self.assertTrue(self.agent.health(landscape=True)["landscape"]["ready"])
        body = request(2, "mmlu_pro", repeats=3)
        result = self.finish(body)
        run = result["run"]
        self.assertEqual(run["status"], "succeeded", run)
        self.assertIsNone(self.agent.health()["latest"])
        self.assertEqual(self.agent.health(landscape=True)["latest"], run)
        events = []
        while len(events) < run["last_seq"]:
            page = self.agent.events(run["id"], len(events))["events"]
            self.assertTrue(page)
            events.extend(page)
        self.assertEqual([e["seq"] for e in events], list(range(1, run["last_seq"] + 1)))
        self.assertEqual(events[-1]["data"]["execution_status"], "completed")
        self.assertEqual(events[-1]["data"]["outcomes"]["evaluation_misses"], 18)
        self.agent.close()
        fresh = Agent(self.database, CONFIG, runner=self.runner)
        self.addCleanup(fresh.close)
        fresh.authenticate("Bearer " + self.bearer)
        self.assertEqual(fresh.start(body), run)
        self.assertEqual(fresh.result(run["id"]), result)
        self.assertIsNone(fresh.worker)
        fresh.close()
        changed = Agent(self.database, replace(CONFIG, commit="f" * 40), runner=self.runner)
        self.addCleanup(changed.close)
        self.assertFalse(changed.health(landscape=True)["landscape"]["ready"])
        with self.assertRaisesRegex(Fault, "diagnostic_required"):
            changed.start(request(3))

    def test_report_must_match_recorded_grades(self):
        self.finish(request(1, "diagnostic"))

        def altered(config, options, emit, stop):
            report = self.runner(config, options, emit, stop)
            grades = report["rows"][0]["scores"]
            grades["correct"] = not grades["correct"]
            return report

        self.agent.runner = altered
        result = self.finish(request(2, "mmlu_pro"))
        self.assertEqual(result["run"]["error"], "invalid_trace")
        self.assertIsNone(result["report"])

    def test_cancel_busy_conflict_and_privacy(self):
        self.finish(request(1, "diagnostic"))
        ready = threading.Event()

        def wait(config, options, emit, stop):
            ready.set()
            stop.wait(5)
            return {}

        self.agent.runner = wait
        run = self.agent.start(request(2))
        self.assertTrue(ready.wait(5))
        with self.assertRaisesRegex(Fault, "busy"):
            self.agent.start(request(3))
        with self.assertRaisesRegex(Fault, "request_conflict"):
            self.agent.start(request(2, "mmlu_pro"))
        self.agent.cancel(run["id"])
        self.agent.worker.join(timeout=5)
        self.assertEqual(self.agent.result(run["id"])["run"]["status"], "cancelled")
        for index, (kind, data) in enumerate(
            (
                ("response", {"response": "private"}),
                ("task_started", {"prompt": "private"}),
                ("prompt_submitted", {"restricted": True, "context": ["private"], "tools": []}),
                ("tool_proposed", {"name": "calculate"}),
            ),
            start=3,
        ):
            self.agent.runner = lambda c, o, emit, stop, k=kind, d=data: emit(k, d)
            result = self.finish(request(index))
            self.assertEqual(result["run"]["status"], "failed")
            self.assertIsNone(result["report"])
            self.assertNotIn("private", json.dumps(self.agent.events(result["run"]["id"], 0)))
