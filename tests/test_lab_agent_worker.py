"""Safety checks, launcher and host instrumentation, without running live inference."""

import asyncio
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, Mock, patch

import httpx

from scripts import windows_tests

SERVICE = Path(__file__).resolve().parents[1] / "services/lab-agent"
with patch.object(sys, "path", [str(SERVICE), *sys.path]):
    import worker
    from lab_agent import Config
    from lab_agent.contracts import Fault, Settings, check_artifact
    from lab_agent.probes import runtime, utilization
    from lab_agent.supervisor import execute, verify_checkout, worker_environment
    from lab_agent.windows import Job

CONFIG = Config("c" * 40, "d" * 64)
OPTIONS = Settings("diagnostic", CONFIG.model, 8192, "baseline", 1, 313)


class WorkerTests(unittest.TestCase):
    def test_offline_summary_uses_specific_arms_and_only_evaluated_trials(self):
        cognitive = Mock(
            run=AsyncMock(
                return_value={"arms": {"full": {"passed": 2, "tasks": 3}}, "cases": ["private"]}
            ),
            dataset_digest=Mock(return_value="a" * 64),
        )
        reasoning = Mock(
            run=AsyncMock(
                return_value={
                    "arms": {"candidate": {"passed": 5, "tasks": 6}},
                    "dataset_digest": "b" * 64,
                }
            )
        )
        memory = Mock(
            run=AsyncMock(
                return_value={
                    "execution": "completed",
                    "version": "synthetic-v1",
                    "summary": {"captured": 5, "evaluated": 4, "passed": 3},
                }
            )
        )
        with patch.object(worker, "import_module", side_effect=[cognitive, reasoning, memory]):
            report = asyncio.run(worker.simulations())
        self.assertEqual(
            report,
            {
                "cognitive": {"passed": 2, "tasks": 3, "revision": "a" * 64},
                "reasoning_candidate": {"passed": 5, "tasks": 6, "revision": "b" * 64},
                "longitudinal": {"passed": 3, "tasks": 4, "revision": "synthetic-v1"},
            },
        )
        check_artifact({"simulations": report}, False)
        cognitive.run.assert_awaited_once_with(313)
        cognitive.dataset_digest.assert_called_once_with(313)
        reasoning.run.assert_awaited_once_with(313)
        memory.run.assert_awaited_once_with()

        cognitive.run.side_effect = RuntimeError("private path")
        with patch.object(worker, "import_module", side_effect=[cognitive, ImportError(), memory]):
            partial = asyncio.run(worker.simulations())
        self.assertEqual(partial["cognitive"], {"error": "failed"})
        self.assertEqual(partial["reasoning_candidate"], {"error": "unavailable"})
        self.assertEqual(partial["longitudinal"], report["longitudinal"])

    def test_no_secret_propagation(self):
        env = {
            "SYSTEMROOT": r"C:\Windows",
            "PATH": "private",
            "PYTHONPATH": "private",
            "VIOLETT_OLLAMA_URL": "private",
            "VIOLETT_OLLAMA_TOKEN": "private",
            "GITHUB_TOKEN": "private",
            "HTTP_PROXY": "private",
        }
        with patch.dict(os.environ, env, clear=True):
            variables = worker_environment()
        self.assertNotIn("private", str(variables))
        self.assertEqual(set(variables), {"SYSTEMROOT", "PATH"})

    def test_checkout_pin_and_clean_tree(self):
        with (
            patch("lab_agent.supervisor.shutil.which", return_value=str(SERVICE / "git.exe")),
            self.assertRaisesRegex(Fault, "git_required"),
        ):
            verify_checkout(CONFIG)
        with patch(
            "lab_agent.supervisor.shutil.which", return_value=str(SERVICE.parents[2] / "git.exe")
        ):
            sha = CONFIG.commit.encode()
            for values in ([b"0" * 40], [sha, b"?? modified.py"]):
                with (
                    patch("subprocess.check_output", side_effect=values),
                    self.assertRaisesRegex(Fault, "checkout_changed"),
                ):
                    verify_checkout(CONFIG)
            with patch("subprocess.check_output", side_effect=[sha, b""]):
                verify_checkout(CONFIG)

    def test_hidden_content_and_restricted_fields_rejected(self):
        for private in (
            {"token": "private"},
            {"thinking": "private"},
            {"tools": [{"password": "private"}]},
            {"text": "< think >private"},
            {"answer_key": "private"},
        ):
            with self.assertRaisesRegex(Fault, "restricted_artifact"):
                check_artifact(private, False)
        for field in ("prompt", "response", "arguments", "result", "review_text"):
            with self.assertRaisesRegex(Fault, "restricted_artifact"):
                check_artifact({field: "private"}, True)
        check_artifact({"thinking": False, "review_text": None}, True)

    def test_compatibility_launcher_extracts_summary_without_logs_or_paths(self):
        # A tiny checkout avoids recursively starting full discovery from its own test.
        root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        (root / "tests").mkdir()
        (root / "tests/test_case.py").write_text(
            "import unittest\nclass Case(unittest.TestCase):\n"
            '    def test_one(self): print("private output", flush=True)\n',
            encoding="utf-8",
        )
        events = []
        with (
            patch.object(windows_tests, "_ROOT", root),
            patch.object(worker, "ROOT", root),
            patch.object(sys, "argv", ["worker.py"]),
        ):
            report = worker.compatibility(lambda k, d: events.append([k, d]))
        self.assertEqual((report["tests"], report["outcome"], report["exit_code"]), (1, "OK", 0))
        public = json.dumps([report, events])
        self.assertNotIn("private", public)
        self.assertNotIn("log", public)
        self.assertNotIn(str(root), public)
        self.assertEqual(events[-1][1]["tests"], 1)

    def test_cpu_and_loopback_ollama_readings(self):
        self.assertIsNone(utilization(None, (10, 20)))
        self.assertIsNone(utilization((10, 20), (10, 20)))
        self.assertEqual(utilization((0, 0), (2, 10)), 80.0)

        def handle(request):
            self.assertEqual(request.method, "GET")
            self.assertIn(request.url.path, ("/api/version", "/api/tags", "/api/ps"))
            if request.url.path == "/api/version":
                return httpx.Response(200, json={"version": "0.40.22"})
            return httpx.Response(
                200,
                json={
                    "models": [
                        {
                            "name": CONFIG.model,
                            "digest": CONFIG.digest,
                            "size": 4096,
                            "size_vram": 4096,
                            "context_length": 8192,
                        }
                    ]
                },
            )

        async def read():
            async with httpx.AsyncClient(
                base_url="http://127.0.0.1:11434", transport=httpx.MockTransport(handle)
            ) as client:
                return await runtime(client, CONFIG)

        self.assertEqual(
            asyncio.run(read()),
            {
                "version": "0.40.22",
                "residency": "warm",
                "context_length": 8192,
                "placement": "gpu",
                "size_vram": 4096,
            },
        )

    @unittest.skipIf(sys.platform == "win32", "Windows is the only live execution platform")
    def test_no_mac_or_linux_execution(self):
        with self.assertRaisesRegex(Fault, "windows_required"):
            execute(CONFIG, OPTIONS, None, threading.Event())

    @unittest.skipUnless(sys.platform == "win32", "Windows Job Object")
    def test_job_cancels_blocked_worker(self):
        job = Job()
        program = (
            "import sys; sys.path.insert(0, sys.argv[1]); "
            "from lab_agent.windows import join_job; join_job(sys.argv[2]); "
            "print('ready', flush=True); sys.stdin.readline()"
        )
        child = subprocess.Popen(
            [sys.executable, "-I", "-B", "-c", program, str(SERVICE), job.name],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
        )
        try:
            self.assertEqual(child.stdout.readline().strip(), b"ready")
            self.assertIsNone(child.poll())
            job.close()
            child.wait(timeout=10)  # stdin stays open until the blocked process has died
        finally:
            job.close()
            child.kill()
            child.wait()
            child.stdin.close()
            child.stdout.close()

    @unittest.skipUnless(sys.platform == "win32", "Windows worker gate")
    def test_supervised_compatibility_worker_on_disposable_suite(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        suite = root / "tests"
        suite.mkdir()
        (suite / "test_probe.py").write_text(
            "import unittest\nclass Probe(unittest.TestCase):\n"
            '    def test_offline(self): print("private worker text")\n',
            encoding="utf-8",
        )
        (root / "scripts").mkdir()
        shutil.copyfile(windows_tests.__file__, root / "scripts/windows_tests.py")
        shutil.copytree(
            SERVICE, root / "services/lab-agent", ignore=shutil.ignore_patterns("__pycache__")
        )
        options = Settings("compatibility", CONFIG.model, 8192, "baseline", 1, 313)
        progress = []
        with (
            patch("lab_agent.supervisor.ROOT", root),
            patch("lab_agent.supervisor.verify_checkout") as verify,
        ):
            report = execute(CONFIG, options, lambda k, d: progress.append(d), threading.Event())
        self.assertEqual(verify.call_count, 2)
        self.assertEqual(report["outcome"], "OK")
        self.assertEqual(report["tests"], 1)
        self.assertEqual(
            report["simulations"],
            {
                name: {"error": "unavailable"}
                for name in ("cognitive", "reasoning_candidate", "longitudinal")
            },
        )
        self.assertEqual(progress[-1]["tests"], 1)
        self.assertNotIn("private worker text", str([report, progress]))
