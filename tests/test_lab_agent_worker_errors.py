"""Exercise the private worker pipe and public failure journal without Windows or Ollama."""

import json
import os
import sys
import threading
import unittest
from io import BytesIO
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from test_lab_agent import CONFIG, DIAGNOSTIC, SERVICE, Agent, request

from violett.prime.routing import ModelError

with patch.object(sys, "path", [str(SERVICE), *sys.path]):
    import worker
    from lab_agent import supervisor
    from lab_agent.contracts import Fault, Settings, check_artifact, encode, worker_error


SETTINGS = request(suite="phase_1_adapter")["settings"]


class WorkerErrorTests(unittest.TestCase):
    def _failed_worker(self, *, exc=None, settings=SETTINGS, report=None):
        wire = encode(["test-job", CONFIG.to_wire(), settings]).encode() + b"\n"
        output = BytesIO()
        streams = SimpleNamespace(
            platform="win32",
            path=[],
            stdin=SimpleNamespace(buffer=BytesIO(wire)),
            stdout=SimpleNamespace(buffer=output),
        )
        with (
            patch.object(worker, "sys", streams),
            patch("lab_agent.windows.join_job") as join,
            patch.object(worker, "dispatch", side_effect=exc, return_value=report) as dispatch,
            self.assertRaises(SystemExit) as failure,
        ):
            worker.main()
        self.assertEqual(failure.exception.code, 1)
        join.assert_called_once_with("test-job")
        self.assertEqual(dispatch.call_count, int(settings == SETTINGS))
        frame = json.loads(output.getvalue())
        self.assertEqual(frame["kind"], "error")
        check_artifact(frame, restricted=True)
        self.assertNotIn("private", encode(frame))
        return frame

    def _supervise(self, frames, emit, code=1):
        child = MagicMock()
        child.__enter__.return_value = child
        child.stdout = BytesIO(b"".join((encode(frame) + "\n").encode() for frame in frames))
        child.wait.return_value = code
        with (
            patch.object(supervisor, "sys", SimpleNamespace(platform="win32", executable="python")),
            patch.object(supervisor, "subprocess") as process,
            patch.object(supervisor, "verify_checkout"),
            patch.object(supervisor, "worker_environment", return_value={}),
            patch.object(supervisor, "Job") as job,
        ):
            job.return_value.name = "test-job"
            process.Popen.return_value = child
            return supervisor.execute(CONFIG, Settings(**SETTINGS), emit, threading.Event())

    def test_raw_debug_only_inherits_stderr_for_opted_in_adapter(self):
        for suite, value, enabled in (
            ("phase_1_adapter", None, False),
            ("phase_1_adapter", "true", False),
            ("diagnostic", "1", False),
            ("phase_1_adapter", "1", True),
        ):
            env = {"SYSTEMROOT": r"C:\Windows", "VIOLETT_OLLAMA_TOKEN": "private"}
            if value is not None:
                env["VIOLETT_DEBUG_RAW"] = value
            settings = Settings(**request(suite=suite)["settings"])
            with (
                self.subTest(suite=suite, value=value),
                patch.dict(os.environ, env, clear=True),
                patch.object(
                    supervisor, "sys", SimpleNamespace(platform="win32", executable="python")
                ),
                patch.object(supervisor, "verify_checkout"),
                patch.object(supervisor, "subprocess") as process,
            ):
                process.Popen.side_effect = StopIteration
                with self.assertRaises(StopIteration):
                    supervisor.execute(CONFIG, settings, self.fail, threading.Event())
                options = process.Popen.call_args.kwargs
                self.assertNotIn("VIOLETT_OLLAMA_TOKEN", options["env"])
                self.assertEqual(options["env"].get("VIOLETT_DEBUG_RAW"), "1" if enabled else None)
                self.assertEqual(options["stderr"], None if enabled else process.DEVNULL)
                self.assertEqual(options["stdout"], process.PIPE)
                self.assertEqual(
                    options["creationflags"], 0 if enabled else process.CREATE_NO_WINDOW
                )

    def test_worker_exception_reaches_run_journal_before_failure(self):
        frame = self._failed_worker(exc=ModelError("digest_mismatch"))

        def runner(config, settings, emit, stop):
            if settings.suite == "diagnostic":
                return DIAGNOSTIC
            return self._supervise([frame], emit)

        agent = Agent(":memory:", CONFIG, runner)
        self.addCleanup(agent.close)
        agent.pair({"code": agent.begin_pair()})
        agent.start(request())
        agent.worker.join(5)
        name = "2" * 32
        agent.start(request(name, suite="phase_1_adapter"))
        agent.worker.join(5)
        result = agent.result(name)
        self.assertEqual(result["run"]["status"], "failed")
        self.assertEqual(result["run"]["error"], "digest_mismatch")
        self.assertIsNone(result["report"])
        events = agent.events(name, 0)["events"]
        self.assertEqual([e["kind"] for e in events], ["run_started", "error", "run_completed"])
        self.assertEqual(events[1]["data"], frame["data"])
        self.assertEqual(frame["data"]["exception_type"], "ModelError")
        self.assertEqual(frame["data"]["reason"], "execution")
        self.assertTrue(frame["data"]["message"])

    def test_validation_and_result_errors_are_distinguished(self):
        invalid = self._failed_worker(settings={**SETTINGS, "candidate_model": "private"})
        self.assertEqual(invalid["data"]["reason"], "validation")
        self.assertEqual(invalid["data"]["error"], "unapproved_candidate")
        self.assertEqual(invalid["data"]["exception_type"], "Fault")
        result = self._failed_worker(report={"private": float("nan")})
        self.assertEqual(result["data"]["reason"], "result")
        self.assertEqual(result["data"]["exception_type"], "ValueError")

    def test_unknown_exception_details_never_cross_the_worker_pipe(self):
        for exc in (
            RuntimeError("private prompt and model answer"),
            KeyError("private path"),
            ModelError("private_code"),
            Fault("private_code"),
            type("private", (Exception,), {})(),
        ):
            with self.subTest(kind=type(exc).__name__):
                frame = self._failed_worker(exc=exc)
                self.assertEqual(frame["data"]["error"], "worker_execution_error")

    def test_worker_crash_without_frame_is_distinct_from_benchmark_error(self):
        events = []
        with self.assertRaisesRegex(Fault, "worker_process_error"):
            self._supervise([], lambda kind, data: events.append((kind, data)))
        self.assertEqual(events, [("error", worker_error(ChildProcessError(), "process"))])

    def test_supervisor_rejects_unsafe_error_or_a_report_after_failure(self):
        frame = self._failed_worker(exc=RuntimeError("private path"))
        unsafe = {**frame, "data": {**frame["data"], "message": "private prompt"}}
        for frames in ([unsafe], [frame, {"report": {}}]):
            with self.assertRaisesRegex(Fault, "invalid_worker_frame"):
                self._supervise(frames, lambda *_: self.fail("Unsafe event forwarded"), code=0)

    def test_ordinary_task_error_does_not_terminate_worker(self):
        frame = {"kind": "error", "data": {"error": "unexpected_call", "failure_source": "model"}}
        events = []
        report = self._supervise(
            [frame, {"report": {"complete": True}}],
            lambda kind, data: events.append((kind, data)),
            code=0,
        )
        self.assertEqual(events, [("error", frame["data"])])
        self.assertEqual(report, {"complete": True})
