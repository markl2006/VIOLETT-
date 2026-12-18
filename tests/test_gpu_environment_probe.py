"""Check that variable isolation reports evidence and never hides a failed control."""

import unittest

from scripts.windows_gpu_environment import investigate


class EnvironmentProbeTests(unittest.TestCase):
    def test_native_program_files_requirement_is_isolated(self):
        report = investigate(
            {
                "SystemRoot": "root",
                "PATH": "system32",
                "ProgramW6432": "native",
                "ProgramData": "cache",
            },
            lambda env: "ProgramW6432" in env,
        )
        self.assertTrue(report["ok"])
        self.assertEqual(report["working_variables"], ["PATH", "ProgramW6432", "SystemRoot"])
        trials = {row["case"]: row["ok"] for row in report["trials"]}
        self.assertFalse(trials["original_systemroot_only"])
        self.assertTrue(trials["add_ProgramW6432"])
        self.assertFalse(trials["remove_ProgramW6432"])

    def test_failed_control_and_unstable_final_confirmation_fail(self):
        env = {"SystemRoot": "root", "PATH": "system32"}
        failed = investigate(env, lambda _: False)
        self.assertFalse(failed["ok"])
        self.assertNotIn("working_variables", failed)
        attempts = 0

        def unstable(_):
            nonlocal attempts
            attempts += 1
            return attempts < 5

        self.assertFalse(investigate(env, unstable)["ok"])
