"""Exercise the actual launcher with tiny disposable suites, never recursive discovery."""

import json
import os
import shutil
import subprocess
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from textwrap import dedent


class WindowsLauncherTests(unittest.TestCase):
    def run_suite(self, body):
        root = Path(self.enterContext(TemporaryDirectory())) / "test project"
        for name in ("scripts", "tests", "src"):
            (root / name).mkdir(parents=True)
        script = root / "scripts/windows_tests.py"
        shutil.copyfile(Path(__file__).resolve().parents[1] / "scripts/windows_tests.py", script)
        (root / "tests/test_sample.py").write_text(dedent(body), encoding="utf-8")
        result = subprocess.run(
            [sys.executable, str(script)],
            cwd=root.parent,
            env={**os.environ, "PYTHONPATH": "", "PYTHONIOENCODING": "ascii"},
            check=False,
            capture_output=True,
            encoding="utf-8",
            timeout=30,
        )
        (out,) = (root / "runtime/windows-tests").iterdir()
        summary = json.loads((out / "summary.json").read_text(encoding="utf-8"))
        log = (out / "unittest.log").read_text(encoding="utf-8")
        self.assertIn(log, result.stdout)
        self.assertEqual(result.returncode, summary["exit_code"])
        return summary, log

    def test_utf8_output_both_streams_and_child_paths(self):
        report, log = self.run_suite("""
            import os, sys, unittest
            from pathlib import Path

            class Example(unittest.TestCase):
                def test_example(self):
                    print("snowman ☃")
                    print("évidence", file=sys.stderr)
                    paths = os.environ['PYTHONPATH'].split(os.pathsep)
                    self.assertIn(str(Path.cwd() / 'src'), paths)
                    self.assertIn(str(Path.cwd()), paths)

                @unittest.skip("fixture")
                def test_skip(self): pass
        """)
        self.assertIn("snowman ☃", log)
        self.assertIn("évidence", log)
        self.assertEqual((report["tests"], report["skipped"], report["exit_code"]), (2, 1, 0))

    def test_import_error_is_visible_and_fails(self):
        report, log = self.run_suite('raise ImportError("broken fixture")')
        self.assertIn("ImportError: broken fixture", log)
        self.assertEqual(report["errors"], 1)
        self.assertNotEqual(report["exit_code"], 0)

    def test_empty_and_truncated_runs_fail_even_after_zero_exit(self):
        for source in ("", "import os; os._exit(0)"):
            with self.subTest(source=source):
                report, _ = self.run_suite(source)
                self.assertNotEqual(report["exit_code"], 0)

    def test_signal_termination_fails(self):
        report, _ = self.run_suite("import os, signal; os.kill(os.getpid(), signal.SIGTERM)")
        self.assertNotEqual(report["returncode"], 0)
        self.assertNotEqual(report["exit_code"], 0)
