"""Development pilot v1 wire fixtures. No live provider, subprocess or hardware."""

import asyncio
import json
import sqlite3
import sys
import tempfile
import threading
import unittest
from contextlib import closing
from copy import deepcopy
from dataclasses import asdict
from email.message import Message
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from test_diagnostics import DIGEST, MODEL, Fixture, ram

from benchmarks.lab_trace import capture
from benchmarks.phase_e import evaluate as pilot
from benchmarks.phase_e.runner import _row
from benchmarks.phase_e.schema import Score

SERVICE = Path(__file__).resolve().parents[1] / "services/lab-agent"
with patch.object(sys, "path", [str(SERVICE), *sys.path]):
    from lab_agent import Agent, Config
    from lab_agent.contracts import RESEARCH, Fault, Settings
    from lab_agent.research import validate, validate_event
    from lab_agent.server import Handler
    from lab_agent.supervisor import LIMIT_SECONDS

CONFIG = Config("c" * 40, DIGEST, MODEL)


def request(i, suite="assistant_pilot", **changes):
    count = 2 if suite in RESEARCH else 1
    settings = Settings(suite, MODEL, 8192, "baseline", count, 313)
    return {"id": f"{i:032x}", "settings": {**asdict(settings), **changes}}


async def failed(provider, task, arm, repeat, mode):
    # Reuse the launcher's observation format without running hundreds of model calls.
    return _row(
        task,
        arm,
        repeat,
        Score(False, "inference_failure"),
        77,
        [{"input_tokens": 80, "output_tokens": 3}],
        {},
        [],
    )


class ResearchTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        driver = Fixture()
        cls.frames = []
        with patch.object(pilot, "trial", failed), capture(lambda k, d: cls.frames.append((k, d))):
            report = asyncio.run(
                pilot.evaluate(
                    driver.provider,
                    DIGEST,
                    commit=CONFIG.commit,
                    live=True,
                    sample=driver.sample,
                    memory=ram,
                )
            )
        if report["scope"] != "injected":
            raise AssertionError("fixture must stay offline")
        # Exercise Agent validation using only the local in-process test worker.
        cls.payload = {**report, "scope": "live", "platform": "win32"}

    def setUp(self):
        self.path = Path(self.enterContext(tempfile.TemporaryDirectory())) / "journal.sqlite3"
        # The injected runner emits 913 frames in a burst. Keep every transaction
        # but don't turn a thread-liveness assertion into a disk flush benchmark.
        self.agent = self.paired_agent(":memory:")

    def paired_agent(self, path):
        agent = Agent(path, CONFIG, self.runner)
        self.addCleanup(agent.close)
        self.token = agent.pair({"code": agent.begin_pair()})
        return agent

    def runner(self, config, settings, emit, stop):
        if settings.suite == "diagnostic":
            return {
                "platform": "win32",
                "scope": "live",
                "ok": True,
                "checks": self.payload["checks"],
            }
        for kind, data in self.frames:
            emit(kind, data)
        report = deepcopy(self.payload)
        report["suite"] = settings.suite
        report["manifest"]["mode"] = RESEARCH[settings.suite]
        if settings.suite == "assistant_matched":
            report["manifest"]["total_limit"] = 8192
        return report

    def finish(self, body):
        run = self.agent.start(body)
        worker = self.agent.worker
        self.assertIsNotNone(worker)
        worker.join(timeout=20)
        self.assertFalse(worker.is_alive(), f"{run['settings']['suite']} worker did not exit")
        return self.agent.result(run["id"])

    def test_capability_and_approval_are_narrow(self):
        legacy = self.agent.health(landscape=True)
        self.assertNotIn("research", legacy)
        negotiated = self.agent.health(landscape=True, research=True)
        self.assertIs(negotiated["research"], True)
        for suite in RESEARCH:
            self.assertEqual(LIMIT_SECONDS[suite], 48 * 3600)
            self.assertNotIn(suite, legacy["suites"])
            self.assertIn(suite, negotiated["suites"])
            with self.assertRaisesRegex(Fault, "diagnostic_required"):
                self.agent.start(request(1, suite))
            for bad in (
                {"repeats": 1},
                {"seed": 314},
                {"model": "different"},
                {"context": 16384},
                {"configuration": "heldout"},
                {"partition": "validation"},
                {"commands": []},
                {"path": "arbitrary"},
                {"mode": "final"},
                {"frozen": {}},
            ):
                with self.assertRaisesRegex(Fault, "invalid_request"):
                    self.agent.start(request(1, suite, **bad))
        self.assertIsNone(self.agent.worker)

    def test_authenticated_header_is_optional_and_duplicates_are_rejected(self):
        headers = Message()
        headers["Tailscale-User-Login"] = "fixture"
        request = SimpleNamespace(
            server=SimpleNamespace(agent=self.agent),
            headers=headers,
            path="/v1/health",
            command="GET",
        )
        with self.assertRaisesRegex(Fault, "unauthorized"):
            Handler._dispatch(request)
        headers["Authorization"] = "Bearer " + self.token
        headers["X-Violett-Landscape"] = "1"
        self.assertNotIn("research", Handler._dispatch(request))
        headers["X-Violett-Research"] = "1"
        self.assertIs(Handler._dispatch(request)["research"], True)
        headers["X-Violett-Research"] = "1"
        with self.assertRaisesRegex(Fault, "invalid_request"):
            Handler._dispatch(request)

    def test_both_presets_complete_without_success_and_reopen(self):
        self.finish(request(1, "diagnostic"))
        completed = []
        for i, suite in enumerate(RESEARCH, 2):
            body = request(i, suite)
            result = self.finish(body)
            self.assertEqual(result["run"]["status"], "succeeded", result["run"])
            self.assertEqual(len(result["report"]["rows"]), 902)
            self.assertEqual(result["report"]["manifest"]["mode"], RESEARCH[suite])
            self.assertFalse(any(r["success"] for r in result["report"]["rows"]))
            self.assertIsNone(self.agent.health(landscape=True)["latest"])
            self.assertEqual(self.agent.health(research=True)["latest"], result["run"])
            completed.append((body, result))
        # Persist the complete SQLite image outside the worker deadline. Check
        # both presets and every page after reopening on a new connection.
        self.assertFalse(self.agent.db.in_transaction)
        with closing(sqlite3.connect(self.path)) as disk:
            self.agent.db.backup(disk)
        self.agent.close()
        with closing(Agent(self.path, CONFIG, self.runner)) as fresh:
            fresh.authenticate("Bearer " + self.token)
            for body, result in completed:
                self.assertEqual(fresh.start(body), result["run"])
                self.assertEqual(fresh.result(body["id"]), result)
                self.assertIsNone(fresh.worker)
                events = []
                while len(events) < result["run"]["last_seq"]:
                    page = fresh.events(body["id"], len(events))["events"]
                    self.assertTrue(page)
                    events.extend(page)
                self.assertEqual([e["seq"] for e in events], list(range(1, len(self.frames) + 3)))
                self.assertEqual(events[0]["kind"], "run_started")
                self.assertEqual(events[-1]["kind"], "run_completed")
                self.assertEqual([(e["kind"], e["data"]) for e in events[1:-1]], self.frames)

    def test_disk_journal_commits_progress_before_exit_and_cancel_survives_restart(self):
        # Retain an actual synchronous disk writer. Observe its committed prefix
        # from another connection while the worker waits outside the Agent lock.
        self.agent = self.paired_agent(self.path)
        self.finish(request(1, "diagnostic"))
        emitted = threading.Event()
        first = next(frame for frame in self.frames if frame[1].get("scored"))

        def pause(config, settings, emit, stop):
            emit(*first)
            emitted.set()
            stop.wait(10)
            return {}

        self.agent.runner = pause
        body = request(2)
        name = body["id"]
        self.agent.start(body)
        self.assertTrue(emitted.wait(5))
        with closing(sqlite3.connect(self.path)) as observer:
            metadata, report = observer.execute(
                "SELECT metadata,report FROM runs WHERE id=?", (name,)
            ).fetchone()
            self.assertEqual(json.loads(metadata)["last_seq"], 2)
            self.assertIsNone(report)
            event = observer.execute(
                "SELECT payload FROM events WHERE run=? AND seq=2", (name,)
            ).fetchone()
            self.assertEqual(json.loads(event[0])["data"], first[1])
        self.assertTrue(self.agent.worker.is_alive())
        with self.assertRaisesRegex(Fault, "not_finished"):
            self.agent.result(name)
        self.agent.cancel(name)
        self.agent.worker.join(timeout=5)
        self.assertFalse(self.agent.worker.is_alive())
        self.agent.close()
        with closing(Agent(self.path, CONFIG, self.runner)) as fresh:
            fresh.authenticate("Bearer " + self.token)
            self.assertEqual(fresh.start(body)["status"], "cancelled")
            self.assertIsNone(fresh.worker)
            self.assertIsNone(fresh.result(name)["report"])
            events = fresh.events(name, 0)["events"]
            self.assertEqual(
                [e["kind"] for e in events], ["run_started", "task_completed", "run_completed"]
            )
            self.assertEqual(events[-1]["data"]["status"], "cancelled")

    def test_corrupt_method_usage_telemetry_summary_or_trace_cannot_complete(self):
        trials = [
            tuple(d[k] for k in ("arm", "task", "repeat", "status", "error", "elapsed_ns"))
            for kind, d in self.frames
            if kind == "task_completed" and d["scored"]
        ]
        options = Settings(**request(1)["settings"])
        probes = {k: d for k, d in self.frames if not d.get("scored")}
        validate(self.payload, options, CONFIG, probes, trials)
        for bad in (
            lambda r: r.update(scope="injected"),
            lambda r: r["manifest"].update(dataset="a" * 64),
            lambda r: r["manifest"].update(claims=0),
            lambda r: r["rows"].pop(),
            lambda r: r["rows"].reverse(),
            lambda r: r["rows"][0].update(gpu_pct=101),
            lambda r: r["rows"][0].update(vram_mib=99000),
            lambda r: r["rows"][0].update(elapsed_ns=79),
            lambda r: r["rows"][0]["calls"][0].update(output_tokens=2049),
            lambda r: r["rows"][0]["metrics"].update(secret_label=True),
            lambda r: r["rows"][0].update(operations=["private"]),
            lambda r: r["checks"]["resident"]["provider"].update(placement="cpu"),
            lambda r: r["checks"]["model"].update(tag="warm"),
            lambda r: r["checks"]["model"].update(template_sha256="d" * 64),
            lambda r: r["checks"].update(version="0.55.0"),
            lambda r: r["checks"]["warmup"].update(elapsed_ns=25),
            lambda r: r["checks"]["resident"]["gpu"].update(utilization_pct=37),
            lambda r: r["checks"]["gpu_before"].update(utilization_pct=101),
            lambda r: r["summary"].update(aa_ok=False),
        ):
            report = deepcopy(self.payload)
            bad(report)
            with self.subTest(bad=bad), self.assertRaises(Fault):
                validate(report, options, CONFIG, probes, trials)

    def test_private_events_and_forged_counters_rejected_before_storage(self):
        for kind, data in (
            ("task_completed", {**self.frames[-1][1], "source": "private"}),
            ("task_completed", {**self.frames[-1][1], "elapsed_ns": True}),
            ("response", {"restricted": True, "text": "private"}),
            ("tool_proposed", {}),
        ):
            with self.assertRaises(Fault):
                validate_event(kind, data, CONFIG)
        self.finish(request(1, "diagnostic"))
        self.agent.runner = lambda c, o, emit, stop: emit("response", {"response": "private"})
        failed_result = self.finish(request(2))
        self.assertEqual(failed_result["run"]["status"], "failed")
        self.assertIsNone(failed_result["report"])
        self.assertNotIn("private", json.dumps(self.agent.events(request(2)["id"], 0)))

    def test_live_health_stays_current_when_journal_samples_are_throttled(self):
        self.finish(request(1, "diagnostic"))
        waiting = threading.Event()

        def hold(c, o, emit, stop):
            waiting.set()
            stop.wait(5)
            return {}

        self.agent.runner = hold
        run = self.agent.start(request(2))
        self.assertTrue(waiting.wait(5))
        for pct in (1, 2, 3):
            self.agent.sample_ready({**self.agent.sample, "cpu_pct": pct})
        self.assertEqual(self.agent.health(research=True)["cpu_pct"], 3)
        self.assertEqual(len(self.agent.events(run["id"], 0)["events"]), 2)
        with self.assertRaisesRegex(Fault, "busy"):
            self.agent.start(request(3))
        self.agent.cancel(run["id"])
        self.agent.worker.join(timeout=5)
        self.assertEqual(self.agent.result(run["id"])["run"]["status"], "cancelled")
