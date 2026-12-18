"""GPU subprocess policy tests use synthetic readings and no installed driver."""

import json
import os
import subprocess
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from benchmarks.diagnostics import _gpu, _gpu_command, _sample, _windows_gpu_environment
from violett.prime.routing import ModelError

GPU = "NVIDIA GeForce RTX 5080, 621.01, 16303, 14140, 3\n"


class GPUEnvironmentTests(unittest.TestCase):
    def test_windows_directories_case_insensitive_without_secrets_or_overrides(self):
        source = {
            "systemroot": r"D:\Windows",
            "windir": r"C:\untrusted",
            "programfiles": r"D:\Program Files (x86)",
            "programw6432": r"D:\Program Files",
            "programdata": r"D:\ProgramData",
            "userprofile": r"D:\Users\GPU",
            "localappdata": r"D:\Users\GPU\AppData\Local",
            "appdata": r"D:\Users\GPU\AppData\Roaming",
            "temp": r"D:\Users\GPU\Temp",
            "tmp": r"D:\Users\GPU\Temp",
            "Path": r"C:\checkout;C:\overrides",
            "CUDA_VISIBLE_DEVICES": "0",
            "NVML_INJECTION64_PATH": r"C:\fake.dll",
            "VIOLETT_OLLAMA_TOKEN": "private",
            "HTTP_PROXY": "private",
        }
        before = dict(source)
        env = _windows_gpu_environment(source)
        self.assertEqual(env["SystemRoot"], r"D:\Windows")
        self.assertEqual(env["WINDIR"], env["SystemRoot"])
        self.assertEqual(env["SystemDrive"], "D:")
        self.assertEqual(env["ProgramW6432"], r"D:\Program Files")
        self.assertEqual(env["ProgramFiles"], r"D:\Program Files (x86)")
        self.assertEqual(len(env), 11)
        for key in ("ProgramData", "USERPROFILE", "LOCALAPPDATA", "APPDATA", "TEMP", "TMP"):
            self.assertEqual(env[key], source[key.lower()])
        self.assertFalse(
            {
                "PATH",
                "CUDA_VISIBLE_DEVICES",
                "NVML_INJECTION64_PATH",
                "VIOLETT_OLLAMA_TOKEN",
                "HTTP_PROXY",
            }
            & env.keys()
        )
        self.assertEqual(source, before)

    def test_missing_optional_directories_and_native_program_files_default(self):
        env = _windows_gpu_environment({})
        self.assertEqual(env["ProgramW6432"], r"C:\Program Files")
        self.assertNotIn("TEMP", env)
        self.assertEqual(len(env), 6)

    def test_invalid_directory_values_fail_closed(self):
        for key in ("SystemRoot", "ProgramFiles", "ProgramW6432", "TEMP"):
            for value in (
                "",
                "relative",
                r"C:relative",
                r"\Windows",
                r"\\server\share",
                r"C:\safe\..\other",
                r"C:\safe;C:\unsafe",
                r"C:\%OVERRIDE%",
                "C:\\bad\0",
            ):
                with self.subTest(key=key, value=value), self.assertRaises(ModelError):
                    _windows_gpu_environment({key: value})

    if sys.platform == "win32":

        def test_windows_child_receives_only_controlled_environment(self):
            _, env = _gpu_command()
            with patch.dict(
                os.environ, {"VIOLETT_OLLAMA_TOKEN": "private", "NVML_INJECTION64_PATH": "private"}
            ):
                child = subprocess.run(
                    [
                        sys.executable,
                        "-I",
                        "-c",
                        "import json, os; print(json.dumps(dict(os.environ)))",
                    ],
                    env=env,
                    cwd=env["SystemRoot"],
                    check=True,
                    timeout=5,
                    capture_output=True,
                    text=True,
                )
            received = {key.upper(): value for key, value in json.loads(child.stdout).items()}
            self.assertEqual(received, {key.upper(): value for key, value in env.items()})

        def test_windows_absolute_selection_and_fixed_search_path(self):
            source = {**os.environ, "PATH": r"C:\untrusted", "NVML_INJECTION64_PATH": "private"}
            with (
                patch.dict(os.environ, source, clear=True),
                patch.object(Path, "is_file") as exists,
            ):
                exists.return_value = True
                primary, env = _gpu_command()
                self.assertEqual(primary, Path(env["SystemRoot"]) / "System32/nvidia-smi.exe")
                self.assertEqual(env["PATH"], str(primary.parent))
                exists.return_value = False
                legacy, env = _gpu_command()
                self.assertEqual(
                    legacy, Path(env["ProgramW6432"]) / "NVIDIA Corporation/NVSMI/nvidia-smi.exe"
                )
                self.assertEqual(
                    env["PATH"].split(";"),
                    [str(Path(env["SystemRoot"]) / "System32"), str(legacy.parent)],
                )
                self.assertTrue(legacy.is_absolute())
                self.assertNotIn("NVML_INJECTION64_PATH", env)


class GPUSamplingTests(unittest.IsolatedAsyncioTestCase):
    async def test_controlled_environment_and_subprocess_contract(self):
        executable = Path(sys.executable).absolute()
        env = {"SystemRoot": r"C:\Windows", "ProgramW6432": r"C:\Program Files"}

        def run(command, **kwargs):
            self.assertEqual(command[0], str(executable))
            self.assertEqual(
                command[1:],
                [
                    "--query-gpu=name,driver_version,memory.total,memory.free,utilization.gpu",
                    "--format=csv,noheader,nounits",
                ],
            )
            self.assertEqual(
                kwargs,
                {
                    "stdin": subprocess.DEVNULL,
                    "stdout": subprocess.PIPE,
                    "stderr": subprocess.DEVNULL,
                    "env": env,
                    "cwd": executable.parent,
                    "text": True,
                    "timeout": 5,
                    "check": True,
                },
            )
            return SimpleNamespace(stdout=GPU)

        with (
            patch("benchmarks.diagnostics._gpu_command", return_value=(executable, env)),
            patch("benchmarks.diagnostics.subprocess.run", side_effect=run),
        ):
            self.assertEqual(_gpu(await _sample())["free_mib"], 14140)

    async def test_process_and_encoding_failures_still_deny_telemetry(self):
        for error in (
            FileNotFoundError("private"),
            PermissionError("private"),
            subprocess.TimeoutExpired("private", 5),
            subprocess.CalledProcessError(255, "private", "Failed to initialize NVML"),
            UnicodeError("private"),
        ):
            with (
                self.subTest(error=type(error).__name__),
                patch("benchmarks.diagnostics.subprocess.run", side_effect=error),
                self.assertRaisesRegex(ModelError, "^gpu_unavailable$"),
            ):
                await _sample()

    async def test_successful_process_cannot_bypass_gpu_validation(self):
        for raw in (
            None,
            GPU * 2,
            GPU.replace("5080", "5090"),
            GPU.replace("14140", "0"),
            GPU.replace(", 3\n", ", 101\n"),
        ):
            with (
                self.subTest(raw=raw),
                patch(
                    "benchmarks.diagnostics.subprocess.run",
                    return_value=SimpleNamespace(stdout=raw),
                ),
                self.assertRaises(ModelError),
            ):
                _gpu(await _sample())
