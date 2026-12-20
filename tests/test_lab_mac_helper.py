"""Local Mac development helper tests use disposable app bundles and checkouts only."""

import contextlib
import hashlib
import io
import json
import os
import plistlib
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from scripts import lab_mac_helper as helper

OLD = "a" * 40
NEW = "b" * 40
SCRIPT = Path(helper.__file__).resolve()
HELPER = SCRIPT.read_bytes()


def bundle(path, commit):
    binary = path / helper.BINARY
    binary.parent.mkdir(parents=True)
    binary.write_text("#!/bin/sh\n# " + commit + "\nexit 1\n")
    binary.chmod(0o700)
    (path / "Contents/Info.plist").write_bytes(
        plistlib.dumps(
            {"CFBundleIdentifier": "com.violett.lab", "CFBundleExecutable": "violett-lab"}
        )
    )
    return path


@unittest.skipUnless(sys.platform == "darwin", "macOS helper")
class MacHelperTests(unittest.TestCase):
    def setUp(self):
        self.scratch = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.root = self.scratch / "VIOLETT-Lab-Dev"
        self.enterContext(patch.object(helper, "ROOT", self.root))
        self.live = self.root / helper.APP
        self.staged = self.root / "staged.app"
        self.previous = self.root / "previous.app"
        self.healthy = self.root / "healthy"
        self.enterContext(patch.object(helper.os, "setsid"))
        self.enterContext(patch.object(helper, "require_quit"))
        self.output = self.enterContext(contextlib.redirect_stdout(io.StringIO()))
        self.addCleanup(os.umask, os.umask(0o077))

    def state(self):
        return json.loads((self.root / "state.json").read_bytes())

    def existing(self):
        bundle(self.live, OLD)
        bundle(self.staged, NEW)
        helper.write("staged.sha256", helper.validate(self.staged).encode())
        helper.status("staged", NEW)
        helper.publish_helper(HELPER)
        self.enterContext(patch.object(helper, "__file__", str(self.root / helper.HELPER)))

    def test_install_never_overwrites_and_failed_install_can_retry(self):
        self.enterContext(patch.object(helper, "reviewed_script", return_value=HELPER))
        with (
            patch.object(helper, "stage", side_effect=helper.Failure("offline")),
            self.assertRaisesRegex(helper.Failure, "offline"),
        ):
            helper.main(["install", NEW])
        self.assertFalse(self.root.exists())
        self.assertEqual(len(list(self.scratch.glob("*-unfinished-*"))), 1)
        with (
            patch.object(helper, "build", side_effect=lambda work, sha: bundle(work / "app", sha)),
            patch.object(helper, "start_and_verify") as verify,
        ):
            helper.main(["install", NEW])
            verify.assert_called_once_with(NEW)
        helper.validate(self.live, NEW)
        code = subprocess.run(
            [self.root / helper.HELPER, "stage", "../main"],
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertNotEqual(code.returncode, 0)
        self.assertIn("Expected install SHA", code.stderr)
        with self.assertRaisesRegex(helper.Failure, "fresh path"):
            helper.main(["install", OLD])
        helper.validate(self.live, NEW)

    def checkout(self, manifest):
        source = self.scratch / "fixture"
        (source / "apps/lab").mkdir(parents=True)
        (source / "lab-development.json").write_text(json.dumps(manifest))
        (source / "scripts").mkdir()
        (source / "scripts" / helper.HELPER).write_bytes(HELPER)
        (source / "apps/lab/.gitignore").write_text("src-tauri/target/\n")

        def git(*args):
            return subprocess.check_output(
                ["/usr/bin/git", *args], cwd=source, env=helper.environment(), text=True
            ).strip()

        git("init", "--initial-branch=main")
        git("add", ".")
        git(
            "-c",
            "user.name=Lab",
            "-c",
            "user.email=test@example.invalid",
            "commit",
            "-m",
            "fixture",
        )
        target = git("rev-parse", "HEAD")
        self.enterContext(patch.object(helper, "UPSTREAM", str(source)))
        return target

    def test_pin_exact_main_before_npm_and_restage_after_interruption(self):
        self.existing()
        target = self.checkout(helper.VERSION)
        run = helper.run
        npm = []

        def fixture(cwd, args, label, **kwargs):
            if args[0] != "npm":
                return run(cwd, args, label, **kwargs)
            npm.append(args)
            if args[1] == "run":
                bundle(cwd / "src-tauri/target/release/bundle/macos" / helper.APP, target)

        with patch.object(helper, "run", fixture):
            with self.assertRaisesRegex(helper.Failure, "main moved"):
                helper.main(["stage", NEW])
            self.assertEqual(npm, [])
            self.assertEqual(self.state()["phase"], "failed")
            helper.status("staging", NEW)
            helper.main(["stage", target])
        self.assertEqual(npm[0][1], "ci")
        self.assertIn("--locked", npm[1])
        self.assertIn("--no-sign", npm[1])
        self.assertEqual(self.state(), {"phase": "staged", "target": target, "error": None})
        helper.validate(self.staged, target)
        helper.validate(self.live, OLD)

    def test_incompatible_checkout_never_starts_npm(self):
        self.existing()
        target = self.checkout({**helper.VERSION, "manager": 2})
        with (
            patch.object(helper, "run", wraps=helper.run) as calls,
            self.assertRaisesRegex(helper.Failure, "Incompatible"),
        ):
            helper.main(["stage", target])
        self.assertFalse(any(call.args[1][0] == "npm" for call in calls.call_args_list))
        helper.validate(self.live, OLD)

    def test_main_moving_during_build_rejects_the_candidate(self):
        self.existing()
        target = self.checkout(helper.VERSION)
        run = helper.run

        def advance(cwd, args, label, **kwargs):
            if args[0] != "npm":
                return run(cwd, args, label, **kwargs)
            if args[1] == "run":
                bundle(cwd / "src-tauri/target/release/bundle/macos" / helper.APP, target)
                run(
                    self.scratch / "fixture",
                    [
                        helper.GIT,
                        "-c",
                        "user.name=Lab",
                        "-c",
                        "user.email=test@example.invalid",
                        "commit",
                        "--allow-empty",
                        "-m",
                        "new main",
                    ],
                    "Advancing fixture",
                )

        with (
            patch.object(helper, "run", advance),
            self.assertRaisesRegex(helper.Failure, "main moved during"),
        ):
            helper.main(["stage", target])
        self.assertEqual(self.state()["phase"], "failed")
        helper.validate(self.live, OLD)

    def test_redirected_receipts_and_shared_files_are_refused(self):
        self.existing()
        receipt = self.root / "helper.sha256"
        real = self.scratch / "outside"
        receipt.rename(real)
        receipt.symlink_to(real)
        with self.assertRaisesRegex(helper.Failure, "redirected"):
            helper.main(["stage", NEW])
        receipt.unlink()
        os.link(real, receipt)
        with self.assertRaisesRegex(helper.Failure, "regular"):
            helper.main(["stage", NEW])
        helper.validate(self.live, OLD)

    def test_clean_controller_and_reviewed_commit_required(self):
        target = self.checkout(helper.VERSION)
        clone = self.scratch / "clone"
        helper.run(self.scratch, [helper.GIT, "clone", helper.UPSTREAM, str(clone)], "Cloning")
        with patch.object(helper, "__file__", str(clone / "scripts" / helper.HELPER)):
            self.assertEqual(helper.reviewed_script(target), HELPER)
            with self.assertRaisesRegex(helper.Failure, "reviewed"):
                helper.reviewed_script(OLD)
            (clone / "untrusted").touch()
            with self.assertRaisesRegex(helper.Failure, "checkout changed"):
                helper.reviewed_script(target)

    def test_dependency_failure_and_staged_binary_mutation_leave_live_app_untouched(self):
        self.existing()
        target = self.checkout(helper.VERSION)
        run = helper.run

        def fail_install(cwd, args, label, **kwargs):
            if args[0] == "npm":
                self.assertEqual(args[1], "ci")
                raise helper.Failure("Dependency install failed")
            return run(cwd, args, label, **kwargs)

        with (
            patch.object(helper, "run", fail_install),
            self.assertRaisesRegex(helper.Failure, "Dependency"),
        ):
            helper.main(["stage", target])
        self.assertEqual(self.state()["phase"], "failed")
        with (self.staged / helper.BINARY).open("ab") as stream:
            stream.write(b"edited")
        with self.assertRaisesRegex(helper.Failure, "changed"):
            helper.activate(NEW, os.getppid())
        helper.validate(self.live, OLD)

    def maintenance_fixture(self):
        self.existing()
        self.enterContext(patch.object(helper, "__file__", str(SCRIPT)))
        self.enterContext(patch.object(helper, "reviewed_script", return_value=HELPER))
        self.enterContext(
            patch.object(helper, "build", side_effect=lambda work, sha: bundle(work / "app", sha))
        )
        prior = HELPER + b"\n# Previous build\n"
        helper.publish_helper(prior)
        return prior

    def test_pre_versioned_helper_upgrade_keeps_verified_backup_and_requires_startup(self):
        legacy = self.maintenance_fixture()
        self.enterContext(patch.object(helper, "LEGACY", hashlib.sha256(legacy).hexdigest()))
        (self.root / "helper.sha256").unlink()
        with patch.object(helper, "start_and_verify") as boot:
            helper.main(["maintain", NEW])
        boot.assert_called_once_with(NEW)
        self.assertEqual((self.root / "previous-helper.py").read_bytes(), legacy)
        self.assertEqual(helper.installed_helper(), HELPER)
        self.assertFalse((self.root / helper.MAINTENANCE).exists())
        helper.validate(self.live, NEW)
        helper.validate(self.previous, OLD)
        output = subprocess.check_output([self.root / helper.HELPER, "version"])
        self.assertEqual(
            output.strip(), (SCRIPT.parents[1] / "lab-development.json").read_bytes().strip()
        )

    def test_replacement_probe_failure_restores_previous_helper(self):
        prior = self.maintenance_fixture()
        with self.assertRaisesRegex(helper.Failure, "Incompatible"):
            helper.maintain(NEW, b'print("{}")')
        self.assertEqual(helper.installed_helper(), prior)
        helper.validate(self.live, OLD)

    def test_failed_app_startup_rolls_back_the_helper_and_app(self):
        prior = self.maintenance_fixture()
        with (
            patch.object(helper, "start_and_verify", side_effect=helper.Failure("unhealthy")),
            self.assertRaisesRegex(helper.Failure, "unhealthy"),
        ):
            helper.main(["maintain", NEW])
        self.assertEqual(helper.installed_helper(), prior)
        helper.validate(self.live, OLD)
        self.assertEqual(self.state()["phase"], "failed")

    def test_interrupted_maintenance_validates_backup_before_recovery(self):
        prior = self.maintenance_fixture()
        with (
            patch.object(helper, "start_and_verify", side_effect=SystemExit),
            patch.object(helper, "rollback_maintenance"),
            self.assertRaises(SystemExit),
        ):
            helper.main(["maintain", NEW])
        self.assertTrue((self.root / helper.MAINTENANCE).is_file())
        with self.assertRaisesRegex(helper.Failure, "recover-helper"):
            helper.main(["stage", NEW])
        helper.write("previous-helper.py", b"broken")
        with self.assertRaisesRegex(helper.Failure, "failed verification"):
            helper.main(["recover-helper", NEW])
        self.assertEqual(helper.installed_helper(), HELPER)
        helper.write("previous-helper.py", prior)
        helper.main(["recover-helper", NEW])
        self.assertEqual(helper.installed_helper(), prior)
        helper.validate(self.live, OLD)
        with self.assertRaisesRegex(helper.Failure, "No interrupted"):
            helper.main(["recover-helper", NEW])

    def test_maintenance_refuses_installed_controller_or_an_in_progress_operation(self):
        self.existing()
        with self.assertRaisesRegex(helper.Failure, "outside"):
            helper.main(["maintain", NEW])
        for lock in [self.root, self.root / ".coordinator.lock"]:
            with helper.locked(lock), self.assertRaisesRegex(helper.Failure, "active"):
                helper.main(["maintain", NEW])
        helper.validate(self.live, OLD)

    def test_preflight_rejects_mismatched_or_redirected_bundle_before_handoff(self):
        self.existing()
        with self.assertRaisesRegex(helper.Failure, "does not match"):
            helper.main(["switch", OLD, str(os.getppid())])
        (self.staged / helper.BINARY).write_text(OLD)
        with self.assertRaisesRegex(helper.Failure, "revision"):
            helper.activate(NEW, os.getppid())
        self.staged.rename(self.scratch / "external")
        self.staged.symlink_to(self.scratch / "external")
        with self.assertRaisesRegex(helper.Failure, "redirected"):
            helper.activate(NEW, os.getppid())
        helper.validate(self.live, OLD)
        self.assertEqual(self.output.getvalue(), "")

    def test_switch_waits_for_parent_and_verifies_launched_process(self):
        self.existing()
        self.healthy.write_text(f"{NEW} 123")
        proc = Mock(pid=123)
        proc.poll.return_value = None

        def exited(pid):
            self.assertEqual(self.output.getvalue(), "READY\n")
            helper.validate(self.live, OLD)

        def started():
            helper.validate(self.live, NEW)
            self.assertEqual(self.state()["phase"], "restarting")
            self.assertFalse(self.healthy.exists())
            self.healthy.write_text(f"{NEW} {proc.pid}\n")
            return proc

        with (
            patch.object(helper, "wait_for_exit", exited),
            patch.object(helper, "launch", started),
            patch.object(helper.time, "sleep"),
        ):
            helper.main(["switch", NEW, str(os.getppid())])
        proc.terminate.assert_not_called()
        self.assertEqual(self.state()["phase"], "ready")
        helper.validate(self.previous, OLD)

    def test_wrong_process_cannot_acknowledge_and_old_build_is_reopened(self):
        self.existing()
        failed = Mock(pid=481)
        failed.poll.return_value = None
        previous = Mock()

        def start():
            if self.previous.exists():
                self.healthy.write_text(f"{NEW} 482")
                return failed
            return previous

        with (
            patch.object(helper, "wait_for_exit"),
            patch.object(helper, "launch", side_effect=start) as launch,
            patch.object(helper.time, "monotonic", side_effect=[0, 1, 100]),
            patch.object(helper.time, "sleep"),
            self.assertRaisesRegex(helper.Failure, "confirm startup"),
        ):
            helper.activate(NEW, os.getppid())
        self.assertEqual(launch.call_count, 2)
        failed.terminate.assert_called_once()
        failed.wait.assert_called_once()
        previous.terminate.assert_not_called()
        helper.validate(self.live, OLD)
        self.assertEqual(self.state()["phase"], "failed")

    def test_recovery_after_interruption_between_renames(self):
        self.existing()
        helper.status("restarting", NEW)
        self.live.rename(self.previous)
        with patch.object(helper, "launch") as launch:
            helper.main(["recover"])
            launch.assert_called_once()
        helper.validate(self.live, OLD)
        self.assertEqual(self.state()["phase"], "failed")
        with self.assertRaisesRegex(helper.Failure, "No interrupted"):
            helper.main(["recover"])

    def test_acknowledged_child_stops_if_health_cannot_be_recorded(self):
        proc = Mock(pid=490)
        proc.poll.return_value = None

        def start():
            self.healthy.write_text(f"{NEW} 490")
            return proc

        self.root.mkdir()
        with (
            patch.object(helper, "launch", start),
            patch.object(helper.time, "sleep"),
            patch.object(helper, "status", side_effect=OSError("storage unavailable")),
            self.assertRaises(OSError),
        ):
            helper.start_and_verify(NEW)
        proc.terminate.assert_called_once()
        proc.wait.assert_called_once()


if __name__ == "__main__":
    unittest.main()
