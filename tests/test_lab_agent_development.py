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
    from agent import require_paired_profile
    from lab_agent.contracts import Fault
    from lab_agent.development import Development, check_versions

OLD = lab.CONFIG.commit
NEW = "b" * 40
ATTEMPT = "d" * 32
REQUEST = {"commit": NEW, "attempt": ATTEMPT}
START = {"stage": NEW, "attempt": ATTEMPT}
PENDING = {"previous": OLD, "target": NEW, "phase": "staging", "attempt": ATTEMPT, "error": None}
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
        self.submit = lambda target, attempt: self.staged.append((target, attempt))

    def test_manual_mode_and_management_authorization(self):
        self.api("development", expected=404)
        self.api("development/update", REQUEST, 404)
        Development(self.service.agent, self.submit)
        for path, body in [("development", None), ("development/update", REQUEST)]:
            self.api(path, body, 401, token="0" * 64)
            self.api(path, body, 403, **{"Tailscale-User-Login": ""})
            self.api(path, body, 403, Origin="https://example.invalid")
        for body in (
            {},
            {"commit": "main", "attempt": ATTEMPT},
            {"commit": NEW},
            {**REQUEST, "attempt": 1},
            {**REQUEST, "attempt": "A" * 32},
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
                "agent": 1,
                "manager": 1,
                "protocol": 1,
                "attempt": None,
                "target": None,
                "commit": OLD,
                "error": None,
            },
        )
        self.assertNotIn("development", self.api("health"))

    def test_exclusive_staging_and_worker_preserve_archived_runs(self):
        control = Development(self.service.agent, self.submit)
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
        control.publish("restarting", NEW, ATTEMPT)
        self.api("runs", lab.request("2" * 32), 409)
        self.assertEqual(self.staged, [(NEW, ATTEMPT)])
        control.publish("failed", NEW, ATTEMPT, "main_changed")
        self.api("development/update", REQUEST, 409)
        self.assertEqual(self.api("development")["attempt"], ATTEMPT)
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

    def test_expected_revision_checked_before_admission_and_legacy_replay(self):
        self.assertNotIn("report_v", self.api("health"))
        self.assertEqual(self.api("health", **{"X-Violett-Report": "1"})["report_v"], 1)
        expected = {"commit": OLD, "digest": lab.CONFIG.digest}
        work = lab.request(suite="compatibility")
        self.api("runs", {**work, "expected": None}, 400)
        for key, mismatch in (("commit", NEW), ("digest", "f" * 64)):
            denied = self.api("runs", {**work, "expected": {**expected, key: mismatch}}, 409)
            self.assertEqual(denied["error"], "revision_mismatch")
        self.assertEqual(self.service.calls, [])
        self.api("runs", work)
        self.service.wait()
        self.api("runs", {**work, "expected": expected}, 409)  # Legacy digest is absent.
        old = self.api(f"runs/{lab.ID}/events?after=0")
        self.assertIsNone(old["events"][0]["data"]["digest"])
        next_id = "2" * 32
        report = {**work, "id": next_id, "expected": expected}
        self.api("runs", report)
        self.service.wait()
        self.api("runs", report)
        new = self.api(f"runs/{next_id}/events?after=0")["events"][0]["data"]
        self.assertEqual(new, {"suite": "compatibility", **expected})
        self.assertEqual(self.api(f"runs/{lab.ID}/events?after=0"), old)
        self.assertEqual(len(self.service.calls), 2)

    def test_manager_and_agent_refuse_missing_and_mismatched_versions(self):
        for values in ({}, {**manager.WIRE, "agent": True}, {**manager.WIRE, "manager": 2}):
            with self.assertRaises(Fault):
                check_versions(values)
            with self.assertRaises(manager.Failure):
                manager.versions(values, manager.WIRE)


class ManagerTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        manager.save(self.root, CURRENT)
        self.old = Mock(identity="original pairing and model")
        self.old.receive.side_effect = [START, StopIteration]
        self.next = Mock(identity=self.old.identity)
        self.next.receive.side_effect = StopIteration

    def state(self):
        return json.loads((self.root / "state.json").read_text(encoding="utf-8"))

    def test_managed_startup_never_creates_a_new_agent_profile(self):
        profile = self.root / "LabAgent"
        with self.assertRaisesRegex(Fault, "use_existing_paired_profile"):
            require_paired_profile(profile)
        self.assertFalse(profile.exists())
        profile.mkdir()
        approval = profile / "approval.json"
        approval.write_bytes(b"approval fixture")
        journal = profile / "journal.sqlite3"
        journal.write_bytes(b"journal fixture")
        require_paired_profile(profile)
        self.assertEqual(approval.read_bytes(), b"approval fixture")
        self.assertEqual(journal.read_bytes(), b"journal fixture")
        if sys.platform != "win32":
            (profile / "journal.sqlite3-wal").symlink_to(approval)
            with self.assertRaisesRegex(Fault, "redirected_agent_profile"):
                require_paired_profile(profile)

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

    def test_reject_incompatible_checkout_before_dependency_setup(self):
        def fetch(tree, binary, *args, **kwargs):
            if binary == "uv.exe":
                self.fail("dependency installer must not run")
            if "switch" in args:
                (tree / "lab-development.json").write_text(
                    json.dumps({**manager.CONTRACT, "agent": 2}), encoding="utf-8"
                )
            return NEW.encode()

        with (
            patch.object(manager, "command", side_effect=fetch),
            patch.object(manager, "clean"),
            self.assertRaisesRegex(manager.Failure, "incompatible_components"),
        ):
            manager.stage(self.root, NEW)

    def test_symlink_targets_and_unsafe_tools_are_refused(self):
        tool = self.root / "git.exe"
        tool.write_text("", encoding="utf-8")
        with (
            patch.dict(os.environ, {"PATH": os.pathsep.join([".", str(self.root)])}),
            self.assertRaisesRegex(manager.Failure, "missing_development_tools"),
        ):
            manager.tool(tool.name, self.root)
        if sys.platform != "win32":  # Windows symlink creation requires additional rights.
            (self.root / CURRENT["directory"]).symlink_to(self.root)
            with self.assertRaisesRegex(manager.Failure, "redirected_development_path"):
                manager.checkout(self.root, CURRENT)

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

    def test_raw_debug_is_local_to_the_running_agent(self):
        for value, probe, enabled in (
            (None, False, False),
            ("true", False, False),
            ("1", True, False),
            ("1", False, True),
        ):
            env = {} if value is None else {"VIOLETT_DEBUG_RAW": value}
            with (
                self.subTest(value=value, probe=probe),
                patch.dict(os.environ, env, clear=True),
                patch.object(manager, "verify", return_value=self.root),
                patch.object(manager, "tool", return_value=Path(sys.executable)),
                patch.object(subprocess, "CREATE_NEW_PROCESS_GROUP", 512, create=True),
                patch.object(subprocess, "Popen", side_effect=StopIteration) as launch,
            ):
                self.assertNotIn("VIOLETT_DEBUG_RAW", manager.environment())
                with self.assertRaises(StopIteration):
                    manager.Child(self.root, CURRENT, None, probe=probe)
                options = launch.call_args.kwargs
                self.assertEqual(options["env"].get("VIOLETT_DEBUG_RAW"), "1" if enabled else None)
                self.assertEqual(options["stderr"], None if enabled else subprocess.DEVNULL)
                self.assertEqual(options["stdout"], subprocess.PIPE)
                self.assertEqual(options["creationflags"], subprocess.CREATE_NEW_PROCESS_GROUP)

    def test_success_switches_after_health_and_preserves_source(self):
        def launch(root, build, listener, deployment):
            self.assertEqual(self.state()["active"], CURRENT)
            if build == CURRENT:
                return self.old
            self.assertEqual(self.state()["deployment"], PENDING)
            return self.next

        with (
            patch.object(manager, "Child", side_effect=launch),
            patch.object(manager, "stage", return_value=CANDIDATE),
            self.assertRaises(StopIteration),
        ):
            manager.run(self.root, None)
        self.old.publish.assert_called_with({**PENDING, "phase": "restarting"})
        self.next.publish.assert_called_with({**PENDING, "phase": "ready"})
        self.assertEqual(self.state()["active"], CANDIDATE)
        self.assertEqual(self.state()["deployment"], {**PENDING, "phase": "ready"})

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
        self.next.publish.assert_called_with(
            {**PENDING, "phase": "failed", "error": "agent_identity_mismatch_previous_restored"}
        )
        self.assertEqual(self.state()["active"], CURRENT)

    def test_candidate_startup_failure_restarts_previous_and_persists_attempt(self):
        with (
            patch.object(manager, "Child", side_effect=[self.old, OSError("private"), self.next]),
            patch.object(manager, "stage", return_value=CANDIDATE),
            self.assertRaises(StopIteration),
        ):
            manager.run(self.root, None)
        self.assertEqual(self.state()["active"], CURRENT)
        self.assertEqual(
            self.state()["deployment"],
            {
                **PENDING,
                "phase": "failed",
                "error": "startup_failed_previous_restored",
            },
        )

    def prepare_maintenance(self):
        script = self.root / "manager.py"
        source = Path(manager.__file__).read_bytes()
        script.write_bytes(source + b"\n# earlier installed controller\n")
        state = {**self.state(), "controller": manager.digest(script.read_bytes())}
        manager.atomic(self.root / "state.json", json.dumps(state).encode())
        candidate = self.root / CANDIDATE["directory"] / manager.CONTROLLER
        candidate.parent.mkdir(parents=True)
        candidate.write_bytes(source)
        self.enterContext(patch.object(manager, "stage", return_value=CANDIDATE))
        self.enterContext(patch.object(manager, "verify"))
        self.enterContext(patch.object(manager, "clean"))
        return state, script

    def test_external_maintenance_probes_installed_copy_and_retains_backup(self):
        state, script = self.prepare_maintenance()
        original = script.read_bytes()
        with (
            patch.object(subprocess, "check_output", return_value=NEW.encode()) as probe,
            patch.object(manager, "tool", return_value=Path(sys.executable)),
        ):
            manager.maintenance(self.root, NEW, install=False)
        self.assertEqual(probe.call_args.args[0][3:5], [script, "probe"])
        self.assertEqual(self.state()["active"], CANDIDATE)
        self.assertFalse((self.root / "maintenance.json").exists())
        self.assertEqual(manager.read(self.root / "previous.json"), state)
        self.assertEqual((self.root / f"manager-{state['controller']}.py").read_bytes(), original)

    def test_rejected_probe_restores_original_controller_and_state(self):
        state, script = self.prepare_maintenance()
        original = script.read_bytes()
        with (
            patch.object(
                manager, "verify_replacement", side_effect=manager.Failure("wrong_revision")
            ),
            self.assertRaisesRegex(manager.Failure, "wrong_revision"),
        ):
            manager.maintenance(self.root, NEW, install=False)
        self.assertEqual(script.read_bytes(), original)
        self.assertEqual(self.state(), state)
        self.assertFalse((self.root / "maintenance.json").exists())

    def test_interrupted_maintenance_rejects_changed_backup_and_replays_offline(self):
        state, script = self.prepare_maintenance()
        original = script.read_bytes()
        backup = self.root / f"manager-{state['controller']}.py"
        backup.write_bytes(b"unexpected")
        (self.root / "maintenance.json").write_text(json.dumps(state), encoding="utf-8")
        manager.save(self.root, CANDIDATE)
        script.write_bytes(b"partial replacement")
        with self.assertRaisesRegex(manager.Failure, "controller_changed"):
            manager.restore(self.root)
        self.assertTrue((self.root / "maintenance.json").exists())
        backup.write_bytes(original)
        manager.restore(self.root)
        self.assertEqual(script.read_bytes(), original)
        self.assertEqual(self.state(), state)
        self.assertFalse((self.root / "maintenance.json").exists())

    def test_dependency_failure_keeps_old_agent_available(self):
        with (
            patch.object(manager, "Child", return_value=self.old) as launch,
            patch.object(manager, "stage", side_effect=manager.Failure("dependency_setup_failed")),
            self.assertRaises(StopIteration),
        ):
            manager.run(self.root, None)
        launch.assert_called_once_with(self.root, CURRENT, None, None)
        self.old.publish.assert_called_with(
            {**PENDING, "phase": "failed", "error": "dependency_setup_failed"}
        )
        self.assertEqual(self.state()["active"], CURRENT)

    def test_interrupted_activation_never_runs_unconfirmed_candidate(self):
        manager.save(self.root, CURRENT, PENDING)
        with (
            patch.object(manager, "Child", return_value=self.next) as launch,
            self.assertRaises(StopIteration),
        ):
            manager.run(self.root, None)
        failed = {**PENDING, "phase": "failed", "error": "interrupted"}
        launch.assert_called_once_with(self.root, CURRENT, None, failed)
        self.next.publish.assert_called_once_with(failed)
        self.assertEqual(self.state()["deployment"], failed)

    def test_same_revision_checks_main_without_restarting(self):
        self.old.receive.side_effect = [{**START, "stage": OLD}, StopIteration]
        with (
            patch.object(manager, "Child", return_value=self.old) as launch,
            patch.object(manager, "check_main") as remote,
            patch.object(manager, "verify") as local,
            self.assertRaises(StopIteration),
        ):
            manager.run(self.root, None)
        remote.assert_called_once_with(self.root, OLD)
        local.assert_called_once_with(self.root, CURRENT)
        launch.assert_called_once_with(self.root, CURRENT, None, None)
        self.old.publish.assert_called_with({**PENDING, "target": OLD, "phase": "ready"})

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
            "print(json.dumps({'pid':os.getpid(),'agent':1,'protocol':1}))\n"
            "boot = json.loads(input())\n"
            "listener = socket.fromshare(bytes.fromhex(boot['listener']))\n"
            "a = Agent(':memory:', Config(boot['commit'], 'd'*64))\n"
            "a.pair({'code':a.begin_pair()})\n"
            "with Server(a, listener.getsockname()[1], listener=listener) as s: managed_loop(s, boot)\n"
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
                patch.object(manager, "tool", return_value=Path(sys.executable)),
                patch.object(subprocess, "Popen", side_effect=interpreter),
            ):
                child = manager.Child(self.root, CURRENT, listener)
                child.close()
                self.assertEqual(child.process.returncode, 0)
