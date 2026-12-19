"""Exercise the paired API and a disposable manager. Never touch an installed Agent."""

import json
import os
import socket
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import test_lab_agent as lab

with patch.object(sys, "path", [str(lab.SERVICE), *sys.path]):
    import manager
    from lab_agent.development import Development

OLD = lab.CONFIG.commit
NEW = "b" * 40
REQUEST = {"commit": NEW}
CURRENT = {"commit": OLD, "directory": "1" * 16}
CANDIDATE = {"commit": NEW, "directory": "2" * 16}


class DevelopmentTests(unittest.TestCase):
    def setUp(self):
        # Use the same real loopback Agent, client and disposable journal as the v1 tests.
        self.service = lab.AgentTests()
        self.addCleanup(self.service.doCleanups)
        self.service.setUp()
        self.addCleanup(self.service.tearDown)
        self.api = self.service.api
        self.staged = []

    def test_manual_mode_and_management_authorization(self):
        self.api("development", expected=404)
        self.api("development/update", REQUEST, 404)
        Development(self.service.agent, self.staged.append)
        for path, body in [("development", None), ("development/update", REQUEST)]:
            self.api(path, body, 401, token="0" * 64)
            self.api(path, body, 403, **{"Tailscale-User-Login": ""})
            self.api(path, body, 403, Origin="https://example.invalid")
        for body in (
            {},
            {"commit": "main"},
            {"commit": "A" * 40},
            {"commit": None},
            {**REQUEST, "url": "local"},
            {**REQUEST, "path": "../prime"},
        ):
            self.api("development/update", body, 400)
        self.assertEqual(self.staged, [])
        self.assertEqual(
            self.api("development"),
            {
                "v": 1,
                "phase": "idle",
                "target": None,
                "commit": OLD,
                "error": None,
            },
        )
        self.assertNotIn("development", self.api("health"))

    def test_exclusive_staging_and_worker_preserve_archived_runs(self):
        control = Development(self.service.agent, self.staged.append)
        self.service.paused = True
        self.api("runs", lab.request())
        self.api("development/update", REQUEST, 409)
        self.assertEqual(self.staged, [])
        self.api(f"runs/{lab.ID}/cancel", {})
        self.service.wait()
        result = self.api(f"runs/{lab.ID}/result")
        self.assertEqual(self.api("development/update", REQUEST), {"v": 1, **REQUEST})
        self.assertEqual(self.api("development")["phase"], "staging")
        self.api("development/update", REQUEST, 409)
        control.publish("restarting", NEW)
        self.api("runs", lab.request("2" * 32), 409)
        self.assertEqual(self.staged, [NEW])
        control.publish("failed", NEW, "main_changed")
        self.assertEqual(self.api("development")["error"], "main_changed")
        self.service.paused = False
        self.api("runs", lab.request("2" * 32))
        self.service.wait()
        self.assertEqual(self.api(f"runs/{lab.ID}/result"), result)

    def test_broken_manager_pipe_unlocks_scheduler(self):
        control = Development(self.service.agent, Mock(side_effect=BrokenPipeError("private")))
        self.api("development/update", REQUEST, 503)
        self.assertFalse(control.busy)
        self.assertEqual(self.api("development")["error"], "manager_unavailable")


class ManagerTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        manager.save(self.root, CURRENT)
        self.old = Mock(identity="original pairing and model")
        self.old.receive.side_effect = [{"stage": NEW}, StopIteration]
        self.next = Mock(identity=self.old.identity)
        self.next.receive.side_effect = StopIteration

    def state(self):
        return json.loads((self.root / "state.json").read_text(encoding="utf-8"))

    def test_only_current_main_can_be_staged(self):
        with patch.object(manager, "command", return_value=OLD.encode()) as run:
            with self.assertRaisesRegex(manager.Failure, "main_changed"):
                manager.stage(self.root, NEW)
            clone = run.call_args_list[0].args
            self.assertIn(manager.ORIGIN, clone)
            self.assertIn("main", clone)
            self.assertEqual(run.call_count, 2)  # no checkout or dependency installation
            with self.assertRaisesRegex(manager.Failure, "invalid_commit"):
                manager.stage(self.root, "../production")
        self.assertEqual(self.state()["active"], CURRENT)

    def test_checkout_isolated_from_user_overrides_and_main_rechecked(self):
        with patch.dict(
            os.environ,
            {
                "GIT_DIR": "foreign",
                "GIT_SSL_NO_VERIFY": "1",
                "UV_PROJECT_ENVIRONMENT": "production",
                "PYTHONPATH": "foreign",
            },
        ):
            env = manager.environment()
            for key in ("GIT_DIR", "GIT_SSL_NO_VERIFY", "UV_PROJECT_ENVIRONMENT", "PYTHONPATH"):
                self.assertNotIn(key, env)
        with (
            patch.object(manager, "verify"),
            patch.object(manager, "command", return_value=NEW.encode()) as run,
            self.assertRaisesRegex(manager.Failure, "main_changed"),
        ):
            manager.stage(self.root, NEW)
        calls = [call.args for call in run.call_args_list]
        self.assertIn(("uv.exe", "--no-config", "sync", "--frozen"), [args[1:5] for args in calls])
        self.assertIn("ls-remote", calls[-1])

    def test_success_switches_after_health_and_preserves_source(self):
        def launch(root, build, listener):
            self.assertEqual(self.state()["active"], CURRENT)
            if build == CURRENT:
                return self.old
            self.assertEqual(self.state()["pending"], NEW)
            return self.next

        with (
            patch.object(manager, "Child", side_effect=launch),
            patch.object(manager, "stage", return_value=CANDIDATE),
            self.assertRaises(StopIteration),
        ):
            manager.run(self.root, None)
        self.old.publish.assert_called_with("restarting", NEW)
        self.next.publish.assert_called_with("ready", NEW)
        self.assertEqual(self.state(), {"active": CANDIDATE, "pending": None})

    def test_wrong_identity_restores_previous_checkout(self):
        failed = Mock(identity="different pairing")
        with (
            patch.object(manager, "Child", side_effect=[self.old, failed, self.next]) as launch,
            patch.object(manager, "stage", return_value=CANDIDATE),
            self.assertRaises(StopIteration),
        ):
            manager.run(self.root, None)
        self.assertEqual(launch.call_args.args[1], CURRENT)
        failed.close.assert_called_once()
        self.next.publish.assert_called_with("failed", NEW, "startup_failed_previous_restored")
        self.assertEqual(self.state(), {"active": CURRENT, "pending": None})

    def test_dependency_failure_keeps_old_agent_available(self):
        with (
            patch.object(manager, "Child", return_value=self.old) as launch,
            patch.object(manager, "stage", side_effect=manager.Failure("dependency_setup_failed")),
            self.assertRaises(StopIteration),
        ):
            manager.run(self.root, None)
        launch.assert_called_once_with(self.root, CURRENT, None)
        self.old.publish.assert_called_with("failed", NEW, "dependency_setup_failed")
        self.assertEqual(self.state()["active"], CURRENT)

    def test_interrupted_activation_never_runs_unconfirmed_candidate(self):
        manager.save(self.root, CURRENT, NEW)
        with (
            patch.object(manager, "Child", return_value=self.next) as launch,
            self.assertRaises(StopIteration),
        ):
            manager.run(self.root, None)
        launch.assert_called_once_with(self.root, CURRENT, None)
        self.next.publish.assert_called_once_with("failed", NEW, "interrupted")
        self.assertIsNone(self.state()["pending"])

    def test_same_revision_checks_main_without_restarting(self):
        self.old.receive.side_effect = [{"stage": OLD}, StopIteration]
        with (
            patch.object(manager, "Child", return_value=self.old) as launch,
            patch.object(manager, "check_main") as remote,
            patch.object(manager, "verify") as local,
            self.assertRaises(StopIteration),
        ):
            manager.run(self.root, None)
        remote.assert_called_once_with(self.root, OLD)
        local.assert_called_once_with(self.root, CURRENT)
        launch.assert_called_once_with(self.root, CURRENT, None)
        self.old.publish.assert_called_with("ready", OLD)

    @unittest.skipUnless(sys.platform == "win32", "Windows shared sockets")
    def test_windows_handoff_uses_private_pipes_and_requires_authentication(self):
        # Use an in-memory service, no monitor, no user profile, no access to the installed PC.
        path = self.root / manager.AGENT
        path.parent.mkdir(parents=True)
        path.write_text(
            "import os, sys, socket, json\n"
            f"sys.path.insert(0, {str(lab.SERVICE)!r})\n"
            "from lab_agent import Agent, Config, Server\n"
            "from lab_agent.development import managed_loop\n"
            "print(json.dumps({'pid':os.getpid()}))\n"
            "boot = json.loads(input())\n"
            "listener = socket.fromshare(bytes.fromhex(boot['listener']))\n"
            "a = Agent(':memory:', Config(boot['commit'], 'd'*64))\n"
            "a.pair({'code':a.begin_pair()})\n"
            "with Server(a, listener.getsockname()[1], listener=listener) as s: managed_loop(s)\n"
            "a.close()\n",
            encoding="utf-8",
        )
        popen = subprocess.Popen

        def interpreter(args, **kwargs):
            return popen([sys.executable, *args[1:]], **kwargs)

        with socket.socket() as listener:
            listener.bind(("127.0.0.1", 0))
            listener.listen(8)
            with (
                patch.object(manager, "verify", return_value=self.root),
                patch.object(manager, "ADDRESS", listener.getsockname()),
                patch.object(subprocess, "Popen", side_effect=interpreter),
            ):
                child = manager.Child(self.root, CURRENT, listener)
                child.close()
                self.assertEqual(child.process.returncode, 0)
