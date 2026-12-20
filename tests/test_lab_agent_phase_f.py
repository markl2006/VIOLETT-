"""Phase F Agent protocol, durable timelines and security using HTTP fixtures only."""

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
from benchmarks.phase_f.evaluate import evaluate
from benchmarks.phase_f.protocol import DEFAULT

SERVICE = Path(__file__).resolve().parents[1] / "services/lab-agent"
with patch.object(sys, "path", [str(SERVICE), *sys.path]):
    from lab_agent import Agent, Config
    from lab_agent.contracts import Fault, Settings
    from lab_agent.phase_f import Timeline
    from lab_agent.server import Handler

CONFIG = Config("c" * 40, DIGEST, MODEL)


def request(number, suite="phase_f", **changes):
    settings = Settings(suite, MODEL, 8192, DEFAULT if suite == "phase_f" else "baseline", 1, 313)
    return {
        "id": f"{number:032x}",
        "settings": {**asdict(settings), **changes},
        "expected": {"commit": CONFIG.commit, "digest": CONFIG.digest},
    }


class PhaseFAgentTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        fixture = Fixture()
        cls.frames = []
        with capture(lambda kind, data: cls.frames.append((kind, data))):
            report = asyncio.run(
                evaluate(
                    fixture.provider,
                    DIGEST,
                    commit=CONFIG.commit,
                    live=True,
                    sample=fixture.sample,
                    memory=ram,
                )
            )
        if report["scope"] != "injected":
            raise AssertionError("test evaluation must remain an offline fixture")
        # Only the injected in-process worker is used. Simulated wire identity lets
        # the same strict Windows report reader run on a Mac test host.
        cls.payload = {**report, "scope": "live", "platform": "win32"}
        cls.probes = {
            kind: data
            for kind, data in cls.frames
            if not data.get("scored")
            and kind
            in {
                "model_identity",
                "environment_validated",
                "resources",
                "generation_completed",
                "task_completed",
            }
        }
        cls.scored = [(kind, data) for kind, data in cls.frames if data.get("scored") is True]

    def setUp(self):
        self.path = Path(self.enterContext(tempfile.TemporaryDirectory())) / "journal.sqlite3"
        self.agent = self.paired(":memory:")

    def paired(self, path):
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
                "checks": deepcopy(self.payload["checks"]),
            }
        for kind, data in self.frames:
            emit(kind, deepcopy(data))
        return deepcopy(self.payload)

    def finish(self, body):
        run = self.agent.start(body)
        worker = self.agent.worker
        self.assertIsNotNone(worker)
        worker.join(20)
        self.assertFalse(worker.is_alive(), "fixture Agent worker did not exit")
        return self.agent.result(run["id"])

    def timeline(self, frames=None):
        timeline = Timeline(Settings(**request(1)["settings"]), CONFIG)
        for kind, data in self.scored if frames is None else frames:
            timeline.append(kind, deepcopy(data))
        return timeline

    def test_negotiation_requires_all_capabilities_and_revision_before_admission(self):
        for flags in (
            {},
            {"phase_f": True},
            {"landscape": True, "phase_f": True},
            {"research": True, "phase_f": True},
        ):
            status = self.agent.health(**flags)
            self.assertNotIn("phase_f", status)
            self.assertNotIn("phase_f", status["suites"])
        self.assertTrue(self.agent.health(phase_f=True, landscape=True, research=True)["phase_f"])
        body = request(1)
        body.pop("expected")
        with self.assertRaisesRegex(Fault, "revision_required"):
            self.agent.start(body)
        with self.assertRaisesRegex(Fault, "revision_mismatch"):
            self.agent.start({**request(1), "expected": {"commit": "d" * 40, "digest": DIGEST}})
        with self.assertRaisesRegex(Fault, "diagnostic_required"):
            self.agent.start(request(1))
        self.assertIsNone(self.agent.worker)

    def test_profile_access_is_closed_and_no_private_or_holdout_fields_accepted(self):
        for change in (
            {"configuration": "heldout"},
            {"configuration": "full:heldout:0:all:practical:standard:trace"},
            {"repeats": 3},
            {"seed": 314},
            {"context": 16384},
            {"path": "private"},
            {"commands": []},
            {"answer_key": "private"},
        ):
            with self.subTest(change=change), self.assertRaisesRegex(Fault, "invalid_request"):
                self.agent.start(request(1, **change))
        self.assertIsNone(self.agent.worker)

    def test_authenticated_health_headers_negotiate_and_duplicate_header_fails(self):
        headers = Message()
        headers["Tailscale-User-Login"] = "fixture"
        incoming = SimpleNamespace(
            server=SimpleNamespace(agent=self.agent),
            headers=headers,
            path="/v1/health",
            command="GET",
        )
        with self.assertRaisesRegex(Fault, "unauthorized"):
            Handler._dispatch(incoming)
        headers["Authorization"] = "Bearer " + self.token
        headers["X-Violett-Landscape"] = "1"
        headers["X-Violett-Research"] = "1"
        self.assertNotIn("phase_f", Handler._dispatch(incoming))
        headers["X-Violett-Phase-F"] = "1"
        self.assertTrue(Handler._dispatch(incoming)["phase_f"])
        headers["X-Violett-Phase-F"] = "1"
        with self.assertRaisesRegex(Fault, "invalid_request"):
            Handler._dispatch(incoming)

    def test_complete_failed_capability_outcomes_persist_and_reopen_unchanged(self):
        self.finish(request(1, "diagnostic"))
        result = self.finish(request(2))
        self.assertEqual(result["run"]["status"], "succeeded", result["run"])
        self.assertEqual(result["report"], self.payload)
        self.assertFalse(any(row["success"] for row in result["report"]["rows"]))
        self.assertIsNone(self.agent.health(landscape=True, research=True)["latest"])
        self.assertEqual(
            self.agent.health(phase_f=True, landscape=True, research=True)["latest"], result["run"]
        )
        with closing(sqlite3.connect(self.path)) as disk:
            self.agent.db.backup(disk)
        self.agent.close()
        with closing(Agent(self.path, CONFIG, self.runner)) as fresh:
            fresh.authenticate("Bearer " + self.token)
            self.assertEqual(fresh.start(request(2)), result["run"])
            self.assertEqual(fresh.result(request(2)["id"]), result)
            self.assertIsNone(fresh.worker)
            events = []
            while len(events) < result["run"]["last_seq"]:
                page = fresh.events(request(2)["id"], len(events))["events"]
                self.assertTrue(page)
                events.extend(page)
            self.assertEqual([(e["kind"], e["data"]) for e in events[1:-1]], self.frames)
            self.assertEqual([e["seq"] for e in events], list(range(1, len(events) + 1)))

    def test_timeline_rejects_duplicate_reorder_missing_or_forged_scored_events(self):
        self.timeline().validate(deepcopy(self.payload), self.probes)
        first = self.scored[0]
        for frames in ([self.scored[1]], [first, first], list(reversed(self.scored))):
            with self.assertRaises(Fault):
                self.timeline(frames)
        tampered = deepcopy(self.scored)
        tampered[1][1]["elapsed_ns"] = True
        with self.assertRaises(Fault):
            self.timeline(tampered)
        with self.assertRaises(Fault):
            self.timeline(self.scored[:-1]).validate(self.payload, self.probes)

    def test_report_tampering_cannot_change_method_usage_summary_or_evidence(self):
        for index, corrupt in enumerate(
            (
                lambda r: r.update(scope="injected"),
                lambda r: r["manifest"].update(dataset="0" * 64),
                lambda r: r["manifest"].update(claims=True),
                lambda r: r["rows"].pop(),
                lambda r: r["rows"].reverse(),
                lambda r: r["rows"][0].update(strategy="private_strategy"),
                lambda r: r["rows"][0]["metrics"].update(secret=1),
                lambda r: r["rows"][0].update(modules=["private_module"]),
                lambda r: r["rows"][0].update(
                    operations=[{"op": "erase", "ok": True, "error": None}]
                ),
                lambda r: r["rows"][0].update(missing=not r["rows"][0]["missing"]),
                lambda r: r["rows"][0]["calls"][0].update(input_tokens=99999),
                lambda r: r["summary"].update(aa_ok=not r["summary"]["aa_ok"]),
            )
        ):
            report = deepcopy(self.payload)
            corrupt(report)
            with self.subTest(index=index), self.assertRaises(Fault):
                self.timeline().validate(report, self.probes)

    def test_cancelled_committed_prefix_survives_restart_without_reexecution(self):
        self.agent = self.paired(self.path)
        self.finish(request(1, "diagnostic"))
        started = threading.Event()
        first = self.scored[0]

        def wait(config, settings, emit, stop):
            emit(first[0], deepcopy(first[1]))
            started.set()
            stop.wait(10)
            return {}

        self.agent.runner = wait
        self.agent.start(request(2))
        self.assertTrue(started.wait(5))
        with closing(sqlite3.connect(self.path)) as reader:
            metadata, report = reader.execute(
                "SELECT metadata,report FROM runs WHERE id=?", (request(2)["id"],)
            ).fetchone()
            self.assertEqual(json.loads(metadata)["last_seq"], 2)
            self.assertIsNone(report)
        self.agent.cancel(request(2)["id"])
        self.agent.worker.join(5)
        self.assertFalse(self.agent.worker.is_alive())
        self.agent.close()
        with closing(Agent(self.path, CONFIG, self.runner)) as reopened:
            reopened.authenticate("Bearer " + self.token)
            self.assertEqual(reopened.start(request(2))["status"], "cancelled")
            self.assertIsNone(reopened.worker)
            self.assertIsNone(reopened.result(request(2)["id"])["report"])
            events = reopened.events(request(2)["id"], 0)["events"]
            self.assertEqual(
                [e["kind"] for e in events], ["run_started", "task_started", "run_completed"]
            )

    def test_private_frames_rejected_before_journal_and_failed_report_stays_empty(self):
        self.finish(request(1, "diagnostic"))

        def disclose(config, settings, emit, stop):
            emit("response", {"restricted": True, "response": "synthetic-private-canary"})
            return deepcopy(self.payload)

        self.agent.runner = disclose
        result = self.finish(request(2))
        self.assertEqual(result["run"]["status"], "failed")
        self.assertIsNone(result["report"])
        self.assertNotIn("private-canary", json.dumps(self.agent.events(request(2)["id"], 0)))
