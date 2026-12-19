"""Local Mac development helper tests use disposable app bundles and checkouts only."""

import contextlib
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
        self.output = self.enterContext(contextlib.redirect_stdout(io.StringIO()))
        self.addCleanup(os.umask, os.umask(0o077))

    def state(self):
        return json.loads((self.root / "state.json").read_bytes())

    def existing(self):
        bundle(self.live, OLD)
        bundle(self.staged, NEW)
        helper.status("staged", NEW)
        self.enterContext(patch.object(helper, "__file__", str(self.root / helper.HELPER)))

    def test_install_never_overwrites_and_failed_install_can_retry(self):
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

    def test_pin_exact_main_before_npm_and_restage_after_interruption(self):
        self.existing()
        source = self.scratch / "fixture"
        (source / "apps/lab").mkdir(parents=True)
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
        run = helper.run
        npm = []

        def fixture(cwd, args, label, **kwargs):
            if args[0] != "npm":
                return run(cwd, args, label, **kwargs)
            npm.append(args)
            if args[1] == "run":
                bundle(cwd / "src-tauri/target/release/bundle/macos" / helper.APP, target)

        with patch.object(helper, "UPSTREAM", str(source)), patch.object(helper, "run", fixture):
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
